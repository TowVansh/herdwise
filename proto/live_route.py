"""Herd Route on Delta's live order books.

  py live_route.py ETH strangle sell 5000              dry run: live public books, simulated fills, places nothing
  py live_route.py ETH strangle sell 50 --testnet      real IOC child orders on Delta's TESTNET (demo money only)

Testnet mode needs the environment variables DELTA_TESTNET_KEY and DELTA_TESTNET_SECRET (a key made in Delta's
demo account). It refuses to send orders to any other host. Never put keys in code or in the repo.

One parent order per leg for the whole crowd; a random start of 0-5 s; a child order every 2 s, each at most half
the visible depth within 1% of the best price and never worse than 2% from it; at 20 s the rest goes at once so no
one is left holding one leg. Every member gets the parent's average price; a partial fill is shared pro-rata with
leftover lots by random draw (router.allocate). The report compares it with everyone sending at once.
"""
import argparse
import json
import os
import random
import statistics
import time
from datetime import datetime, timezone

import delta_rest_client.delta_rest_client as drc
import numpy as np
from delta_rest_client import DeltaRestClient, OrderType, TimeInForce

from live import next_daily_expiry
from router import Replay, allocate, crowd

PROD, TESTNET = "https://api.india.delta.exchange", "https://cdn-ind.testnet.deltaex.org"
HERE = os.path.dirname(os.path.abspath(__file__))
SLICE_EVERY_S, WINDOW_S, SHARE, BAND, CAP = 2.0, 20.0, 0.5, 0.01, 0.02
MIN_IMPACT_PTS = 0.3  # route only if the crowd at once would lose this much more than one contract (points of premium)


def sync_clock(client):
    """Delta rejects a signature more than 5 s old; the PC clock can be off, so sign with the exchange's time."""
    offset = client.get_ticker("BTCUSD")["timestamp"] / 1e6 - time.time()
    drc.get_time_stamp = lambda: str(int(time.time() + offset))
    return offset


def pick_legs(client, u, structure):
    tick = client.get_tickers({"contract_types": "call_options,put_options"})
    exp = next_daily_expiry(datetime.now(timezone.utc)).strftime("%d%m%y")
    rows = {t["symbol"]: t for t in tick if t["symbol"].split("-")[1:2] == [u] and t["symbol"].endswith("-" + exp)}
    spot = statistics.median(float(t["spot_price"]) for t in rows.values() if t.get("spot_price"))
    strikes = lambda cp: sorted(float(t["strike_price"]) for s, t in rows.items() if s[0] == cp)  # noqa: E731
    sym = lambda cp, k: f"{cp}-{u}-{k:g}-{exp}"  # noqa: E731
    if structure == "strangle":
        kp = min(strikes("P"), key=lambda k: abs(k - spot * 0.975))
        kc = min(strikes("C"), key=lambda k: abs(k - spot * 1.025))
        legs = [sym("P", kp), sym("C", kc)]
    else:
        ka = min(set(strikes("P")) & set(strikes("C")), key=lambda k: abs(k - spot))
        legs = [sym("C", ka), sym("P", ka)]
    return legs, {s: rows[s] for s in legs}, spot


def book(client, sym):
    ob = client.get_l2_orderbook(sym)
    side = lambda rows: [(float(r["price"]), float(r["size"])) for r in rows]  # noqa: E731
    return side(ob.get("buy", [])), side(ob.get("sell", []))


def mid(b):
    return (b[0][0][0] + b[1][0][0]) / 2 if b[0] and b[1] else None


class Leg:
    def __init__(self, client, sym, info, testnet):
        self.client, self.sym, self.testnet = client, sym, testnet
        self.pid, self.tick = info["product_id"], float(info.get("tick_size") or 0.1)
        self.replay = Replay({})
        self.got = self.cost = 0.0
        self.children = []

    def snap(self, t):
        b = book(self.client, self.sym)
        self.replay.by_k[t] = b
        self.replay.keys = sorted(self.replay.by_k)
        return b

    def child(self, t, side, q, limit):
        if q <= 0:
            return 0.0
        if self.testnet:
            px = None if limit is None else drc.round_by_tick_size(limit, self.tick, "ceil" if side == "sell" else "floor")
            o = self.client.place_order(self.pid, int(q), side, limit_price=px,
                                        order_type=OrderType.LIMIT if px else OrderType.MARKET,
                                        time_in_force=TimeInForce.IOC if px else None,
                                        client_order_id=f"herd{int(time.time() * 1000) % 10 ** 9}")
            filled = float(o["size"]) - float(o.get("unfilled_size") or 0)
            avg = float(o.get("average_fill_price") or 0)
        else:
            filled, cost = self.replay.fill(t, side, q, limit)
            avg = cost / filled if filled else 0.0
        self.got, self.cost = self.got + filled, self.cost + filled * avg
        self.children.append({"t": round(t, 1), "asked": int(q), "filled": filled, "avg": round(avg, 4), "limit": limit})
        return filled


def run(u, structure, side, q_total, testnet=False, seed=None, max_start_s=5.0, force_route=False):
    if testnet:
        key, secret = os.environ.get("DELTA_TESTNET_KEY"), os.environ.get("DELTA_TESTNET_SECRET")
        if not key or not secret:
            raise SystemExit("Set DELTA_TESTNET_KEY and DELTA_TESTNET_SECRET (a Delta demo-account key).")
        client = DeltaRestClient(base_url=TESTNET, api_key=key, api_secret=secret)
        assert client.base_url == TESTNET, "orders go to testnet only"
        sync_clock(client)
    else:
        client = DeltaRestClient(base_url=PROD)  # public books only; nothing is ever sent here
    rng, np_rng = random.Random(seed), np.random.default_rng(seed)
    legs_syms, info, spot = pick_legs(client, u, structure)
    legs = [Leg(client, s, info[s], testnet) for s in legs_syms]
    members = crowd(np_rng, q_total)

    t0 = time.time()
    first = [leg.snap(0.0) for leg in legs]
    mid0 = sum(mid(b) for b in first)
    sign = 1 if side == "sell" else -1
    loss = lambda p: sign * (mid0 - p) / mid0 * 100  # % of premium lost vs the mid  # noqa: E731
    # Everyone at once (simulated on the same live books): each member eats the book in turn.
    naive_reps = [Replay({0.0: b}) for b in first]
    naive = []
    for qm in members:
        price = 0.0
        for rep in naive_reps:
            g, c = rep.fill(0.0, side, qm)
            price += c / g if g else float("nan")
        naive.append(price)
    finite = [(p, m) for p, m in zip(naive, members) if p == p]
    naive_avg = sum(loss(p) * m for p, m in finite) / max(1, sum(m for _, m in finite))
    one_contract = sum((b[0] if side == "sell" else b[1])[0][0] for b in first)
    impact = naive_avg - loss(one_contract) if len(finite) == len(naive) else float("inf")
    # The rule from the architecture: route only when the crowd's own impact is worth more than waiting.
    route = force_route or impact >= MIN_IMPACT_PTS

    start = rng.uniform(0, max_start_s) if route else 0.0
    time.sleep(start)
    left = {leg.sym: float(q_total) for leg in legs}
    while route and time.time() - t0 < start + WINDOW_S and any(v > 0 for v in left.values()):
        t = time.time() - t0
        for leg in legs:
            bids, asks = leg.snap(t)
            lv = bids if side == "sell" else asks
            if not lv or left[leg.sym] <= 0:
                continue
            best = lv[0][0]
            band = sum(sz for px, sz in lv if (px >= best * (1 - BAND) if side == "sell" else px <= best * (1 + BAND)))
            limit = best * (1 - CAP) if side == "sell" else best * (1 + CAP)
            left[leg.sym] -= leg.child(t, side, int(min(left[leg.sym], max(1.0, SHARE * band))), limit)  # whole contracts
        time.sleep(SLICE_EVERY_S)
    for leg in legs:  # the rest (or, without routing, everything) goes at once
        if left[leg.sym] > 0:
            t = time.time() - t0
            leg.snap(t)
            left[leg.sym] -= leg.child(t, side, left[leg.sym], None)

    filled = min(leg.got for leg in legs)
    alloc = allocate(members, int(filled), rng=np_rng)
    parent = sum(leg.cost / leg.got for leg in legs if leg.got)
    losses = [loss(p) for p, _ in finite]
    res = {"mode": "testnet orders" if testnet else "dry run on live books (no orders)",
           "time_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), "legs": legs_syms,
           "spot": round(spot, 2), "crowd_contracts_per_leg": q_total, "members": len(members),
           "crowd_impact_pts": round(impact, 3), "route_threshold_pts": MIN_IMPACT_PTS,
           "decision": "Herd Route" if route else "send at once: the book is deep enough, waiting would cost more",
           "start_s": round(start, 1), "filled_per_leg": filled,
           "our_loss_pct_of_premium": round(loss(parent), 3),
           "everyone_at_once_avg_loss_pct": round(naive_avg, 3),
           "everyone_at_once_first_to_last_gap_pts": round(max(losses) - min(losses), 3) if losses else None,
           "members_out_of_book_at_once": sum(1 for p in naive if p != p),
           "children": {leg.sym: leg.children for leg in legs},
           "allocation_sample": [{"ordered": int(m), "got": int(a)} for m, a in list(zip(members, alloc))[:5]]}
    out = os.path.join(HERE, "out", f"live_route_{int(time.time())}.json")
    json.dump(res, open(out, "w"), indent=1)
    return res, out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("underlying", choices=["BTC", "ETH"])
    ap.add_argument("structure", choices=["strangle", "straddle"])
    ap.add_argument("side", choices=["sell", "buy"])
    ap.add_argument("contracts", type=int, help="crowd size, contracts per leg")
    ap.add_argument("--testnet", action="store_true")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--force-route", action="store_true", help="route even when the book is deep enough (demo)")
    a = ap.parse_args()
    res, out = run(a.underlying, a.structure, a.side, a.contracts, a.testnet, a.seed, force_route=a.force_route)
    print(json.dumps({k: v for k, v in res.items() if k != "children"}, indent=1))
    print("children per leg:", {k: len(v) for k, v in res["children"].items()}, "| report:", out)
