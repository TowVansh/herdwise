"""Carry out Guardian's plan: real limit orders on Delta's testnet with the team's own API key.

Each order is immediate-or-cancel with the price limit the plan gave it, set as the same distance from fair price
on the testnet's own book (testnet prices differ from Delta India's, so a limit copied from the live book would not
mean the same thing). After the clips, Guardian measures the real fills: if the legs filled unevenly, it flattens the
unmatched delta on the perpetual (the HEDGE action), whatever the plan said, so nobody is left holding one leg naked.

Without a testnet key the same steps run against Delta India's live book as a simulation, clearly labelled: nothing
is sent and nothing is filled.

Iceberg: Delta's order API has no iceberg or display-size option, so Guardian builds one: post-only limit orders, one
small tip at a time, each placed once the previous one has filled, no worse than the trader's limit, for up to 20 s;
then the rest is cancelled. In a simulation a resting tip counts as filled only by real trades printed on Delta India
after it was posted, at or through its price (through it, when it joined others at the same price rather than
improving the best price).
"""
import asyncio
import math
import time
import uuid
from datetime import datetime, timezone

from .engine import gap_delta
from .feed import _taker
from .model import walk

MAX_RUNS = 3
HEDGE_SLIP = 0.003  # the hedge's price limit: 0.3% through the perp's best price (its book is deep)


def round_tick(px, tick, up):
    n = px / tick
    return round((math.ceil(n - 1e-9) if up else math.floor(n + 1e-9)) * tick, 10)


def passive_price(side, bids, asks, limit, tick):
    """Where a resting order waits: never crossing the book, never worse than the limit, and one tick better than the
    best price on its own side when the spread leaves room (then it is first in the queue). Returns (price, improved)."""
    bb, ba = bids[0][0], asks[0][0]
    if side == "sell":
        p = ba - tick if ba - tick > bb + 1e-12 else ba
        p = round_tick(max(p, limit), tick, up=True)
        return p, p < ba - 1e-12
    p = bb + tick if bb + tick < ba - 1e-12 else bb
    p = round_tick(min(p, limit), tick, up=False)
    return p, p > bb + 1e-12


class Run:
    def __init__(self, result, mode):
        self.id = uuid.uuid4().hex[:10]
        self.started = time.time()
        self.result, self.mode = result, mode
        self.state, self.events, self.fills, self.hedge, self.brief, self.error = "running", [], {}, None, None, None
        self.calls = []  # the API requests Guardian made for this run (never the key or signature)

    def log(self, kind, text, **data):
        self.events.append({"t": round(time.time() - self.started, 2),
                            "utc": datetime.now(timezone.utc).strftime("%H:%M:%S"), "kind": kind, "text": text, **data})

    def view(self):
        r = self.result or {}
        return {"id": self.id, "state": self.state, "mode": self.mode, "events": self.events, "fills": self.fills,
                "hedge": self.hedge, "brief": self.brief, "error": self.error, "decision": r.get("decision"),
                "calls": self.calls,
                "headline": r.get("headline"), "order": r.get("order"), "fire_at": getattr(self, "fire_at", None),
                "elapsed": round(time.time() - self.started, 1)}


class Executor:
    def __init__(self, prod, testnet, market, time_scale=1.0):
        self.prod, self.testnet, self.market, self.time_scale = prod, testnet, market, time_scale
        self.runs, self.journal = {}, []
        self._testnet_tickers, self._tt_at = {}, 0.0

    @property
    def mode(self):
        return "testnet" if self.testnet.can_trade else "simulated"

    def busy(self):
        return sum(1 for r in self.runs.values() if r.state == "running") >= MAX_RUNS

    def armed(self):
        return next((r for r in self.runs.values() if r.state == "armed"), None)

    def arm(self, fire_at, clock, decide_fn, jitter_s=(1.0, 3.0)):
        """Wait for the top of the hour on Delta's clock, decide on the books of that moment, then act.
        A copy engine fires a second or two after the hour; the start is randomised so it can't be timed to the ms."""
        import random
        run = Run({"decision": None, "headline": None, "order": None}, self.mode)
        run.state, run.fire_at = "armed", fire_at.isoformat()
        delay = random.uniform(*jitter_s)
        run.log("armed", f"Armed: Guardian decides on Delta's live books at {fire_at:%H:%M:%S} UTC "
                         f"(+{delay:.1f} s, like a copy engine) and acts at once")
        self.runs[run.id] = run

        async def go():
            try:
                wait = fire_at.timestamp() + delay - clock()
                if wait > 0:
                    await asyncio.sleep(wait)
                run.state = "running"
                run.log("fire", f"{datetime.now(timezone.utc):%H:%M:%S} UTC: the herd fires; reading the books now")
                run.result, snap = await decide_fn()
                await self._go(run, snap)
            except Exception as e:
                run.error = f"{type(e).__name__}: {getattr(e, 'code', None) or e}"
                run.log("error", f"Stopped: {run.error}")
                run.state = "error"
        asyncio.create_task(go())
        return run

    def start(self, result, snap):
        run = Run(result, self.mode)
        self.runs[run.id] = run
        if len(self.runs) > 200:
            for k in sorted(self.runs, key=lambda k: self.runs[k].started)[:50]:
                self.runs.pop(k, None)
        asyncio.create_task(self._go(run, snap))
        return run

    # ------------------------------------------------------------------ venue helpers
    async def _venue_legs(self, snap):
        """Testnet product for each leg: the same symbol if listed, else the nearest strike of the same expiry."""
        if self.mode != "testnet":
            out = {leg.symbol: {"symbol": leg.symbol, "product_id": leg.product_id, "tick": leg.tick} for leg in snap.legs}
            out[snap.perp_symbol] = {"symbol": snap.perp_symbol, "product_id": snap.perp_product_id, "tick": 0.05}
            return out
        if time.time() - self._tt_at > 30:
            rows = await self.testnet.tickers("call_options,put_options,perpetual_futures")
            self._testnet_tickers, self._tt_at = {t["symbol"]: t for t in rows}, time.time()
        tt, out = self._testnet_tickers, {}
        for leg in snap.legs:
            t = tt.get(leg.symbol)
            if t is None:
                cp, u, _, exp = leg.symbol.split("-")
                same = [x for s, x in tt.items() if s.startswith(f"{cp}-{u}-") and s.endswith("-" + exp)]
                if not same:
                    raise RuntimeError(f"{leg.symbol}: no {cp} {u} option for that expiry on the testnet")
                t = min(same, key=lambda x: abs(float(x["strike_price"]) - leg.strike))
            out[leg.symbol] = {"symbol": t["symbol"], "product_id": int(t["product_id"]),
                               "tick": float(t.get("tick_size") or leg.tick)}
        p = tt.get(snap.perp_symbol)
        out[snap.perp_symbol] = {"symbol": snap.perp_symbol, "product_id": int(p["product_id"]) if p else snap.perp_product_id,
                                 "tick": float((p or {}).get("tick_size") or 0.5)}
        return out

    async def _book(self, symbol):
        return await (self.testnet if self.mode == "testnet" else self.prod).book(symbol)

    async def _send(self, run, venue, side, size, limit, tag, reduce_only=False, book=None):
        """One immediate-or-cancel limit order. Returns (filled, average price, order id or None).
        In a simulation the fill walks `book`, the same snapshot the limit was set on."""
        if size <= 0:
            return 0, None, None
        body = {"product_id": venue["product_id"], "size": int(size), "side": side, "order_type": "limit_order",
                "limit_price": str(limit), "time_in_force": "ioc", "client_order_id": f"gdn{run.id}{tag}"}
        if reduce_only:
            body["reduce_only"] = True
        if self.mode == "testnet":
            try:
                o = await self.testnet.place_order(venue["product_id"], size, side, limit_price=limit, tif="ioc",
                                                   reduce_only=reduce_only, client_id=f"gdn{run.id}{tag}")
            except Exception as e:
                run.calls.append({"method": "POST", "path": "/v2/orders", "host": "Delta testnet", "body": body,
                                  "response": {"error": str(getattr(e, "code", e))}})
                raise
            filled = int(float(o.get("size") or size) - float(o.get("unfilled_size") or 0))
            avg = float(o["average_fill_price"]) if o.get("average_fill_price") else None
            run.calls.append({"method": "POST", "path": "/v2/orders", "host": "Delta testnet", "body": body,
                              "response": {k: o.get(k) for k in ("id", "state", "size", "unfilled_size",
                                                                 "average_fill_price", "product_symbol")}})
            return filled, avg, o.get("id")
        run.calls.append({"method": "POST", "path": "/v2/orders", "host": "simulation, not sent", "body": body,
                          "response": None})
        bids, asks = book or await self._book(venue["symbol"])
        levels = [(p, s) for p, s in (bids if side == "sell" else asks) if (p >= limit if side == "sell" else p <= limit)]
        avail = sum(s for _, s in levels)
        filled = int(min(size, avail))
        return filled, (walk(levels, filled) if filled else None), None

    # ------------------------------------------------------------------ the run
    async def _go(self, run, snap):
        r = run.result
        o = r["order"]
        try:
            run.log("start", f"{'Delta testnet, real orders' if run.mode == 'testnet' else 'Simulation on Delta India live books (no testnet key set): nothing is sent'}"
                             f" · decision {r['decision']}")
            if r["decision"] == "BLOCK":
                run.log("block", "Blocked: no order sent. " + r["headline"])
                return self._finish(run, snap, {})
            venues = await self._venue_legs(snap)
            for leg in snap.legs:
                v = venues[leg.symbol]
                if v["symbol"] != leg.symbol:
                    run.log("map", f"{leg.symbol} is not listed on the testnet; using {v['symbol']} (nearest strike)")
            fills = {leg.symbol: {"venue": venues[leg.symbol]["symbol"], "asked": 0, "filled": 0, "cost": 0.0,
                                  "mid_sum": 0.0, "orders": []} for leg in snap.legs}
            orders = [a for a in r["actions"] if a["kind"] == "order"]
            t0 = time.time()
            for at_s in sorted({a["at_s"] for a in orders}):
                clip = [a for a in orders if a["at_s"] == at_s]
                wait = t0 + at_s * self.time_scale - time.time()
                if wait > 0:
                    run.log("wait", f"Waiting {wait:.0f} s for the book to refill before clip {clip[0]['clip']}")
                    await asyncio.sleep(wait)
                await asyncio.gather(*[self._clip_leg(run, a, venues[a["symbol"]], fills[a["symbol"]], o["side"])
                                       for a in clip])
            icebergs = [a for a in r["actions"] if a["kind"] == "iceberg"]
            if icebergs:
                await asyncio.gather(*[self._iceberg_leg(run, a, venues[a["symbol"]], fills[a["symbol"]], o["side"])
                                       for a in icebergs])
            for a in r["actions"]:
                if a["kind"] == "cancel":
                    run.log("cancel", a["text"])
            try:
                await self._hedge(run, snap, venues, fills, o["side"])
            except Exception as e:
                run.error = run.error or f"{type(e).__name__}: {getattr(e, 'code', None) or e}"
                run.log("error", f"Hedge rejected: {getattr(e, 'code', None) or e}. Close the uneven leg by hand.")
            if run.error and not any(v["filled"] for v in fills.values()):
                run.state = "error"
                run.log("error", f"Nothing was filled: {run.error}")
                self._journal(run)
                return
            self._finish(run, snap, fills)
        except Exception as e:  # report every failure on screen; never retry an order blindly
            run.error = f"{type(e).__name__}: {getattr(e, 'code', None) or e}"
            run.log("error", f"Stopped: {run.error}")
            run.state = "error"
            self._journal(run)

    async def _clip_leg(self, run, a, venue, f, side):
        bids, asks = await self._book(venue["symbol"])
        if not bids or not asks:
            run.log("skip", f"{venue['symbol']}: no two-sided book on the venue right now; clip {a['clip']} not sent")
            f["asked"] += a["size"]
            return
        mid = (bids[0][0] + asks[0][0]) / 2
        raw = mid * (1 - a["allow_pct"]) if side == "sell" else mid * (1 + a["allow_pct"])
        limit = round_tick(raw, venue["tick"], up=(side == "sell"))
        try:
            filled, avg, oid = await self._send(run, venue, side, a["size"], limit, f"{a['clip']}{venue['symbol'][0]}",
                                                book=(bids, asks))
        except Exception as e:  # one rejected order must not stop the run before the legs are checked and hedged
            err = f"{type(e).__name__}: {getattr(e, 'code', None) or e}"
            run.error = run.error or err
            f["asked"] += a["size"]
            run.log("error", f"Clip {a['clip']}: {side} {a['size']} {venue['symbol']} rejected: {err}")
            return
        f["asked"] += a["size"]
        f["filled"] += filled
        f["cost"] += filled * (avg or 0)
        f["mid_sum"] += filled * mid
        f["orders"].append({"clip": a["clip"], "size": a["size"], "filled": filled, "avg": avg, "limit": limit,
                            "mid": mid, "id": oid})
        slip = None if not filled or not avg else ((mid - avg) if side == "sell" else (avg - mid)) / mid
        run.log("order", f"Clip {a['clip']}: {side} {a['size']} {venue['symbol']} limit {limit:g} (mid {mid:g}) -> "
                         f"filled {filled}" + (f" at {avg:g}" if avg else "") +
                         (f", {slip * 100:.2f}% from fair price" if slip is not None else "") +
                         (f" · order #{oid}" if oid else ""), symbol=venue["symbol"], filled=filled, avg=avg,
                limit=limit, order_id=oid)

    # ------------------------------------------------------------------ the iceberg
    async def _iceberg_leg(self, run, a, venue, f, side):
        """Rest a["size"] contracts in the book, one tip of a["tip"] at a time, for up to a["window_s"] seconds."""
        deadline = time.time() + a["window_s"] * self.time_scale
        left, n, rested = a["size"], 0, 0
        f["asked"] += a["size"]
        run.log("iceberg", f"Iceberg: {side} {left} {venue['symbol']} waits in the book, {a['tip']} shown at a time, "
                           f"for up to {a['window_s']} s", symbol=venue["symbol"])
        while left > 0 and time.time() < deadline:
            bids, asks = await self._book(venue["symbol"])
            if not bids or not asks:
                await asyncio.sleep(self.time_scale)
                continue
            mid = (bids[0][0] + asks[0][0]) / 2
            raw = mid * (1 - a["allow_pct"]) if side == "sell" else mid * (1 + a["allow_pct"])
            limit = round_tick(raw, venue["tick"], up=(side == "sell"))
            price, improved = passive_price(side, bids, asks, limit, venue["tick"])
            tip = min(a["tip"], left)
            n += 1
            try:
                filled, avg, oid, placed = await self._rest(run, venue, side, tip, price, improved, f"I{n}{venue['symbol'][0]}",
                                                            deadline)
            except Exception as e:  # a rejected tip ends this leg's iceberg; the fills so far still count
                err = f"{type(e).__name__}: {getattr(e, 'code', None) or e}"
                run.error = run.error or err
                run.log("error", f"Iceberg tip {n} on {venue['symbol']} rejected: {err}")
                break
            if not placed:  # post-only refused (the book moved onto our price): read the book again and re-price
                run.log("iceberg", f"Iceberg tip {n}: {price:g} would have crossed the book; re-pricing")
                await asyncio.sleep(self.time_scale)
                continue
            rested += filled
            left -= filled
            f["filled"] += filled
            f["cost"] += filled * (avg or 0)
            f["mid_sum"] += filled * mid
            f["orders"].append({"clip": f"iceberg {n}", "size": tip, "filled": filled, "avg": avg, "limit": price,
                                "mid": mid, "id": oid, "resting": True})
            edge = None if not filled or not avg else ((avg - mid) if side == "sell" else (mid - avg)) / mid
            run.log("iceberg", f"Iceberg tip {n}: {side} {tip} {venue['symbol']} rested at {price:g} (mid {mid:g}, "
                               f"limit {limit:g}) -> filled {filled}" +
                    (f", {edge * 100:+.2f}% vs fair price" if edge is not None else "") +
                    (f" · order #{oid}" if oid else ""), symbol=venue["symbol"], filled=filled, avg=avg, order_id=oid)
            if filled < tip:
                break  # the window ran out before this tip filled
        f["rested"] = f.get("rested", 0) + a["size"]
        f["rested_filled"] = f.get("rested_filled", 0) + rested
        if left > 0:
            run.log("cancel", f"Iceberg on {venue['symbol']}: {rested} of {a['size']} filled while resting; the other "
                              f"{left} cancelled after {a['window_s']} s, never chased")

    async def _rest(self, run, venue, side, size, price, improved, tag, deadline):
        """One post-only tip, resting until it fills or the deadline. Returns (filled, avg, order id, placed)."""
        body = {"product_id": venue["product_id"], "size": int(size), "side": side, "order_type": "limit_order",
                "limit_price": str(price), "time_in_force": "gtc", "post_only": True,
                "client_order_id": f"gdn{run.id}{tag}"}
        if self.mode == "testnet":
            try:
                o = await self.testnet.place_order(venue["product_id"], size, side, limit_price=price, tif="gtc",
                                                   post_only=True, client_id=f"gdn{run.id}{tag}")
            except Exception as e:
                run.calls.append({"method": "POST", "path": "/v2/orders", "host": "Delta testnet", "body": body,
                                  "response": {"error": str(getattr(e, "code", e))}})
                if "post_only" in str(getattr(e, "code", e)).lower():
                    return 0, None, None, False
                raise
            run.calls.append({"method": "POST", "path": "/v2/orders", "host": "Delta testnet", "body": body,
                              "response": {k: o.get(k) for k in ("id", "state", "size", "unfilled_size")}})
            oid, polls = o.get("id"), 0
            if o.get("state") == "cancelled" and float(o.get("unfilled_size") or 0) >= size:
                return 0, None, oid, False  # post-only orders that would cross are cancelled on arrival
            while True:
                filled = int(float(o.get("size") or size) - float(o.get("unfilled_size") or 0))
                if filled >= size or o.get("state") in ("closed", "cancelled") or time.time() >= deadline:
                    break
                await asyncio.sleep(min(1.0 * self.time_scale, max(0.0, deadline - time.time())))
                o, polls = await self.testnet.get_order(oid), polls + 1
            if filled < size and o.get("state") not in ("closed", "cancelled"):
                c = await self.testnet.cancel_order(oid, venue["product_id"])
                run.calls.append({"method": "DELETE", "path": "/v2/orders", "host": "Delta testnet",
                                  "body": {"id": oid, "product_id": venue["product_id"]},
                                  "response": {k: c.get(k) for k in ("id", "state", "size", "unfilled_size")} | {"status_checks": polls}})
                o = c or o
                filled = int(float(o.get("size") or size) - float(o.get("unfilled_size") or 0))
            avg = float(o["average_fill_price"]) if o.get("average_fill_price") else (price if filled else None)
            return filled, avg, oid, True
        run.calls.append({"method": "POST", "path": "/v2/orders", "host": "simulation, not sent", "body": body,
                          "response": None})
        posted = time.time() + getattr(self.prod, "offset_s", 0.0)  # Delta's clock
        filled, seen = 0, {}
        while filled < size and time.time() < deadline:
            await asyncio.sleep(min(1.0 * self.time_scale, max(0.0, deadline - time.time())))
            try:
                rows = await self.prod.trades(venue["symbol"])
            except Exception:
                continue
            count = {}
            for r in rows:
                key = (int(r["timestamp"]), float(r["price"]), float(r["size"]), _taker(r))
                count[key] = count.get(key, 0) + 1
            for key, c in sorted(count.items()):
                new, seen[key] = c - seen.get(key, 0), max(c, seen.get(key, 0))
                ts, px, sz, taker = key
                if new <= 0 or ts / 1e6 <= posted:
                    continue
                hit = (taker == "buy" and (px > price or (improved and px >= price))) if side == "sell" else \
                      (taker == "sell" and (px < price or (improved and px <= price)))
                if hit:
                    filled += int(min(sz * new, size - filled))
        return filled, (price if filled else None), None, True

    async def _hedge(self, run, snap, venues, fills, side):
        got = [fills[leg.symbol]["filled"] for leg in snap.legs]
        gap = gap_delta(snap.legs, side, got)
        n = int(round(-gap / snap.perp_contract_value))
        if n == 0:
            if len(set(got)) > 1:
                run.log("hedge", f"Legs filled {got}: the unmatched delta ({gap:+.4f} {snap.u}) is under one "
                                 f"{snap.perp_symbol} contract, so no hedge is needed")
            return
        v = venues[snap.perp_symbol]
        bids, asks = await self._book(v["symbol"])
        hside = "buy" if n > 0 else "sell"
        best = asks[0][0] if hside == "buy" else bids[0][0]
        limit = round_tick(best * (1 + HEDGE_SLIP) if hside == "buy" else best * (1 - HEDGE_SLIP), v["tick"],
                           up=(hside == "buy"))
        filled, avg, oid = await self._send(run, v, hside, abs(n), limit, "H", book=(bids, asks))
        run.hedge = {"symbol": v["symbol"], "side": hside, "size": abs(n), "filled": filled, "avg": avg, "id": oid,
                     "gap_delta": gap}
        run.log("hedge", f"Hedge: legs filled {got}, unmatched delta {gap:+.4f} {snap.u} -> {hside} {abs(n)} "
                         f"{v['symbol']} -> filled {filled}" + (f" at {avg:g}" if avg else "") +
                         (f" · order #{oid}" if oid else ""), symbol=v["symbol"], filled=filled, avg=avg, order_id=oid)

    # ------------------------------------------------------------------ the brief
    def _finish(self, run, snap, fills):
        r, o = run.result, run.result["order"]
        run.fills = {k: {kk: vv for kk, vv in v.items() if kk != "cost"} | {
            "avg": (v["cost"] / v["filled"]) if v["filled"] else None,
            "slip": ((v["mid_sum"] - v["cost"]) if o["side"] == "sell" else (v["cost"] - v["mid_sum"])) / v["mid_sum"]
            if v["filled"] and v["mid_sum"] else None} for k, v in fills.items()}
        n = r["numbers"]
        did = {"sell": "sold", "buy": "bought"}[o["side"]]
        art = "an" if o["u"] == "ETH" else "a"
        lines = [f"{datetime.now(timezone.utc):%H:%M} UTC: you {did} {art} {o['u']} {o['structure']}, {o['size']} per "
                 f"leg" + (f", with {o['copies']:,} copies of the same order at the top of the hour" if o["timing"] == "herd"
                           else ", on its own") + "."]
        lines.append(f"Guardian saw a crowd of {n['crowd']:,} contracts per leg; the model priced it at "
                     + (f"{n['cost_p50'] * 100:.2f}% of premium (P10-P90 {n['cost_p10'] * 100:.2f}-{n['cost_p90'] * 100:.2f}%)"
                        if n.get("cost_p50") is not None else "more than the visible book holds")
                     + f" against your {n['limit'] * 100:.2f}% limit.")
        lines.append(f"Decision: {r['decision']}. {r['headline']}.")
        if r["decision"] == "BLOCK":
            lines.append("No order went out, so nothing was filled at a bad price.")
        else:
            parts = []
            for k, v in run.fills.items():
                parts.append(f"{v['venue']}: {v['filled']} of {v['asked']} filled"
                             + (f" at {v['avg']:g}, {v['slip'] * 100:.2f}% from fair price" if v.get("avg") and v.get("slip") is not None else ""))
            lines.append(("On Delta's testnet: " if run.mode == "testnet" else "Simulated on Delta India's live book: ")
                         + "; ".join(parts) + ".")
            rested = sum(v.get("rested", 0) for v in fills.values())
            if rested:
                got = sum(v.get("rested_filled", 0) for v in fills.values())
                lines.append(f"Iceberg: {got} of {rested} rested contracts filled at your resting price, paying no "
                             f"spread" + ("" if got == rested else "; the rest was cancelled, never chased") +
                             ("" if run.mode == "testnet" else " (counted only from real trades printed on Delta India "
                              "at or through that price)") + ".")
            if run.hedge:
                h = run.hedge
                lines.append(f"The legs filled unevenly, so Guardian {'bought' if h['side'] == 'buy' else 'sold'} "
                             f"{h['filled']} {h['symbol']} to flatten {h['gap_delta']:+.4f} {snap.u} of delta.")
        v = r["value"]
        if v.get("saved_usd"):
            lines.append(f"For the whole crowd, Guardian's plan instead of sending everything at once keeps about "
                         f"${v['saved_usd']:,.0f} of premium with the subscribers at this firing.")
        if v.get("first_copy") is not None and n.get("last_member") is not None and math.isfinite(n["last_member"]) \
                and o["timing"] == "herd":
            lines.append(f"All at once, the last copies would have paid {n['last_member'] * 100:.2f}% vs "
                         f"{v['first_copy'] * 100:.2f}% for the first. With Guardian every copy gets the same price.")
        run.brief = lines
        run.state = "done"
        run.log("done", "Finished")
        self._journal(run)

    def _journal(self, run):
        r, o = run.result, run.result["order"]
        self.journal.insert(0, {"id": run.id, "utc": datetime.now(timezone.utc).strftime("%H:%M:%S"), "mode": run.mode,
                                "order": f"{o['side']} {o['u']} {o['structure']} {o['size']}/leg",
                                "crowd": r["numbers"]["crowd"], "decision": r["decision"], "state": run.state,
                                "filled": {k: v.get("filled") for k, v in run.fills.items()},
                                "hedge": run.hedge and f"{run.hedge['side']} {run.hedge['filled']} {run.hedge['symbol']}",
                                "error": run.error})
        del self.journal[100:]

    # ------------------------------------------------------------------ account
    async def account(self):
        if self.mode != "testnet":
            return {"mode": "simulated", "positions": [], "balances": []}
        pos, bal, orders = await asyncio.gather(self.testnet.positions(), self.testnet.balances(),
                                                self.testnet.open_orders(), return_exceptions=True)
        def ok(x):
            return [] if isinstance(x, Exception) else x
        return {"mode": "testnet",
                "positions": [{"symbol": p.get("product_symbol") or (p.get("product") or {}).get("symbol"),
                               "size": p.get("size"), "entry": p.get("entry_price"), "product_id": p.get("product_id"),
                               "upnl": p.get("unrealized_pnl")} for p in ok(pos) if float(p.get("size") or 0) != 0],
                "balances": [{"asset": b.get("asset_symbol"), "balance": b.get("balance"),
                              "available": b.get("available_balance")} for b in ok(bal)
                             if float(b.get("balance") or 0) != 0],
                "open_orders": len(ok(orders)),
                "error": next((f"{type(x).__name__}: {getattr(x, 'code', x)}" for x in (pos, bal) if isinstance(x, Exception)), None)}

    async def close_all(self):
        """Close every testnet position with reduce-only market orders (to reset the demo account)."""
        if self.mode != "testnet":
            return {"closed": [], "note": "simulation mode: there are no positions"}
        out = []
        for p in await self.testnet.positions():
            size = int(float(p.get("size") or 0))
            if size:
                try:
                    o = await self.testnet.place_order(p["product_id"], abs(size), "sell" if size > 0 else "buy",
                                                       reduce_only=True, client_id=f"gdnclose{p['product_id']}")
                    out.append({"product_id": p["product_id"], "size": size, "state": o.get("state")})
                except Exception as e:
                    out.append({"product_id": p["product_id"], "size": size, "error": str(getattr(e, "code", e))})
        return {"closed": out}
