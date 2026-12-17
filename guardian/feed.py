"""Live herd monitor on Delta India's public trade tape.

A herd leaves a mark on the public tape: many separate taker orders for the same option, on the same side, within a
couple of seconds (proto/real_herds.py: on recorded data such bursts hit 75% of tops of the hour vs 13% of ordinary
minutes). This module watches the tape live and finds those bursts as they happen.

Primary source: Delta's public WebSocket (all_trades on the options of the next two daily expiries within 3% of spot,
v2/ticker on the perps for realised volatility). If the WebSocket can't connect (some proxies block it), it falls back
to polling the public REST trades of the strikes nearest spot, which is coarser: REST trade times are whole seconds,
so a burst then counts trades instead of separate orders.
"""
import asyncio
import json
import math
import statistics
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from .delta import PROD_WS
from .market import PERP, daily_expiries

US = 1_000_000
BURST_N, BURST_S = 5, 2.0          # >= 5 separate taker orders, same option and side, within 2 s
KEEP_S, BAND = 900, 0.03


class Feed:
    def __init__(self, prod, market, prefer_ws=True):
        self.prod, self.market, self.prefer_ws = prod, market, prefer_ws
        self.counts = defaultdict(lambda: {"BTC": 0, "ETH": 0})      # exchange second -> option trades
        self.recent = defaultdict(deque)                               # (sym, side) -> (t, size, second), last 2 s
        self.active = {}                                               # (sym, side) -> open burst
        self.bursts = deque(maxlen=400)
        self.tops = {}                                                 # top of the hour (s) -> summary
        self.mids = {u: deque() for u in PERP}                         # (t, perp mid)
        self.seen, self.last_ts = {}, {}                               # REST de-duplication
        self.symbols, self.exps = {}, []
        self.mode, self.status, self.offset_s = "starting", "starting", 0.0
        self.started = time.time()
        self.task = None

    # ------------------------------------------------------------------ clock and helpers
    def now(self):
        """Delta's clock in seconds."""
        return time.time() + self.offset_s

    def start(self):
        self.task = asyncio.create_task(self._run())

    async def _pick(self):
        tick = await self.market.option_tickers(max_age=60)
        now = datetime.now(timezone.utc)
        exps = [e.strftime("%d%m%y") for e in daily_expiries(now, 2)]
        out = {}
        for u in PERP:
            rows = [t for s, t in tick.items() if s.split("-")[1] == u and s.split("-")[3] in exps]
            spots = [float(t["spot_price"]) for t in rows if t.get("spot_price")]
            if spots:
                spot = statistics.median(spots)
                out[u] = sorted((t["symbol"] for t in rows if abs(float(t["strike_price"]) / spot - 1) <= BAND),
                                key=lambda s: (s.split("-")[3] != exps[0], abs(float(s.split("-")[2]) / spot - 1)))
        self.symbols, self.exps = out, exps

    def _expired(self):
        if not self.exps:
            return False
        e = datetime.strptime(self.exps[0] + "12", "%d%m%y%H").replace(tzinfo=timezone.utc)
        return self.now() >= e.timestamp()

    # ------------------------------------------------------------------ main loop
    async def _run(self):
        ws_failures = 0
        while True:
            began = time.time()
            try:
                await self.prod.sync_clock(force=True)
                self.offset_s = self.prod.offset_s
                await self._pick()
                if self.prefer_ws and ws_failures < 3:
                    await self._run_ws()
                else:
                    await self._run_rest()
                    ws_failures = 0  # after a REST spell (30 min), try the WebSocket again
            except asyncio.CancelledError:
                raise
            except Exception as e:  # a network blip must never end the monitor
                if self.mode in ("starting", "websocket"):
                    ws_failures = 0 if time.time() - began > 120 else ws_failures + 1  # long sessions were fine
                self.status = f"reconnecting ({type(e).__name__})"
                print(f"[feed] {self.status}: {e}", flush=True)
                await asyncio.sleep(3)

    async def _run_ws(self):
        import aiohttp
        syms = [s for v in self.symbols.values() for s in v]
        picked = time.time()
        async with aiohttp.ClientSession() as s, s.ws_connect(PROD_WS, heartbeat=20) as ws:
            await ws.send_json({"type": "subscribe", "payload": {"channels": [
                {"name": "all_trades", "symbols": syms}, {"name": "v2/ticker", "symbols": list(PERP.values())}]}})
            self.mode, self.status = "websocket", f"live: {len(syms)} options on Delta's WebSocket"
            print(f"[feed] {self.status}", flush=True)
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                self._ws_msg(json.loads(msg.data))
                if time.time() - picked > 1800 or self._expired():
                    break  # re-pick strikes and expiries every 30 minutes, and right after an expiry

    def _ws_msg(self, m):
        """One message from Delta's WebSocket: a trade, the snapshot of recent trades, or a perp ticker."""
        typ = m.get("type")
        if typ == "all_trades" and isinstance(m.get("timestamp"), int):
            self._trade(m["timestamp"] / US, m.get("symbol", ""), float(m.get("size", 0)), _taker(m), distinct=True)
        elif typ == "all_trades_snapshot":
            for x in sorted(m.get("trades") or [], key=lambda x: x.get("timestamp", 0)):
                if isinstance(x.get("timestamp"), int):
                    self._trade(x["timestamp"] / US, m.get("symbol") or x.get("symbol", ""), float(x.get("size", 0)),
                                _taker(x), distinct=True)
        elif typ == "v2/ticker" and m.get("symbol") in PERP.values():
            q = m.get("quotes") or {}
            if q.get("best_bid") and q.get("best_ask"):
                self._mid(m["symbol"][:3], (float(q["best_bid"]) + float(q["best_ask"])) / 2)

    async def _run_rest(self):
        self.mode = "rest"
        per_u = 6
        syms = [s for v in self.symbols.values() for s in v[:per_u]]
        self.status = f"live: {len(syms)} options polled over REST (WebSocket unavailable here)"
        print(f"[feed] {self.status}", flush=True)
        picked, i = time.time(), 0
        while time.time() - picked < 1800 and not self._expired():
            sym = syms[i % len(syms)]
            i += 1
            try:
                rows = await self.prod.trades(sym)
                self._rest_trades(sym, rows)
                if i % 4 == 0:
                    perps = await self.market.perp_tickers(max_age=2.0)
                    for u, p in PERP.items():
                        q = (perps.get(p) or {}).get("quotes") or {}
                        if q.get("best_bid") and q.get("best_ask"):
                            self._mid(u, (float(q["best_bid"]) + float(q["best_ask"])) / 2)
            except Exception as e:
                self.status = f"polling hiccup ({type(e).__name__}), retrying"
            self._close_bursts()
            await asyncio.sleep(0.35)

    def _rest_trades(self, sym, rows):
        """Add trades not seen before. REST times are whole seconds, so identical trades are counted by multiplicity."""
        mult = defaultdict(int)
        for r in rows:
            mult[(int(r["timestamp"]), float(r["price"]), float(r["size"]), _taker(r))] += 1
        horizon = (self.now() - KEEP_S) * US
        last = self.last_ts.get(sym, 0)
        for key, n in sorted(mult.items()):
            if key[0] < horizon or key[0] < last - 2 * US:  # too old, or far behind what this symbol already showed
                continue
            k2 = (sym,) + key
            new = n - self.seen.get(k2, 0)
            if new > 0:
                self.seen[k2] = n
                for _ in range(new):
                    self._trade(key[0] / US, sym, key[2], key[3], distinct=False)
                last = max(last, key[0])
        self.last_ts[sym] = last
        if len(self.seen) > 20000:
            self.seen = {k: v for k, v in self.seen.items() if k[1] >= horizon}

    # ------------------------------------------------------------------ state updates
    def _mid(self, u, mid):
        d = self.mids[u]
        d.append((self.now(), mid))
        while d and d[0][0] < self.now() - KEEP_S - 60:
            d.popleft()

    def _trade(self, t, sym, size, taker, distinct):
        parts = sym.split("-")
        if len(parts) != 4 or parts[1] not in PERP:
            return
        if distinct and 0 < time.time() - t + 60 < 120:
            # a live trade's exchange time can't be later than Delta's clock now, so it raises the clock estimate
            self.offset_s = max(self.offset_s, t - time.time())
        u = parts[1]
        sec = int(t)
        self.counts[sec][u] += 1
        if len(self.counts) > KEEP_S + 120:
            for old in [k for k in self.counts if k < sec - KEEP_S]:
                del self.counts[old]
        if not taker:
            return
        key = (sym, taker)
        q = self.recent[key]
        if distinct and q and abs(q[-1][0] - t) < 1e-6:
            q[-1] = (q[-1][0], q[-1][1] + size, q[-1][2])  # same timestamp: one taker order sweeping resting orders
        else:
            q.append((t, size, int(t)))
        while q and t - q[0][0] > BURST_S:
            q.popleft()
        if q and q[0][0] > t:  # an older trade arrived late: keep the window in time order
            q = self.recent[key] = deque(sorted(q))
        b = self.active.get(key)
        if b and t - b["to"] > BURST_S:  # the burst on this option and side is over (in trade time)
            self._finish_burst(key)
            b = None
        if b:
            if not (distinct and abs(b["to"] - t) < 1e-6):
                b["orders"] += 1
            b["from"], b["to"], b["contracts"] = min(b["from"], t), max(b["to"], t), b["contracts"] + size
        else:
            # REST times are whole seconds, so one big order sweeping the book looks like many trades in one second:
            # there a burst needs more trades, spread over at least two different seconds
            need = BURST_N if distinct else 2 * BURST_N
            if len(q) >= need and (distinct or len({x[2] for x in q}) >= 2):
                self.active[key] = {"sym": sym, "u": u, "side": taker, "from": q[0][0], "to": t, "orders": len(q),
                                    "contracts": sum(x[1] for x in q), "exact": distinct}

    def _finish_burst(self, key):
        b = self.active.pop(key)
        self.bursts.append(b)
        self._top_log(b)

    def _close_bursts(self):
        """Close bursts that went quiet (wall clock), for when no newer trade on that option arrives."""
        now = self.now()
        for key, b in list(self.active.items()):
            if now - b["to"] > BURST_S + 1:
                self._finish_burst(key)

    def _top_log(self, b):
        top = int(b["from"] // 3600 * 3600)
        if b["from"] - top <= 10:
            e = self.tops.setdefault(top, {"bursts": 0, "orders": 0, "biggest": None})
            e["bursts"] += 1
            e["orders"] += b["orders"]
            if not e["biggest"] or b["orders"] > e["biggest"]["orders"]:
                e["biggest"] = _pub(b)

    # ------------------------------------------------------------------ reads
    def rv(self, u):
        """Realised volatility of the perp mid over the last 60 s and 900 s (as proto/impact.py computes it)."""
        d = list(self.mids.get(u, []))
        now = self.now()
        out = []
        for secs in (60, 900):
            x = [m for t, m in d if t >= now - secs]
            out.append(math.sqrt(sum(math.log(b / a) ** 2 for a, b in zip(x, x[1:]))) if len(x) > 2 and
                       d and d[0][0] <= now - secs * 0.8 else float("nan"))
        return tuple(out)

    def herd_now(self, u=None, symbols=None, within_s=10):
        now = self.now()
        live = [b for b in list(self.active.values()) + list(self.bursts)[-50:] if now - b["to"] <= within_s]
        return [_pub(b) for b in live if (u is None or b["u"] == u) and (symbols is None or b["sym"] in symbols)]

    def series(self, seconds=180):
        end = int(self.now())
        return [{"s": s - end, "BTC": self.counts[s]["BTC"] if s in self.counts else 0,
                 "ETH": self.counts[s]["ETH"] if s in self.counts else 0} for s in range(end - seconds, end)]

    def burst_ratio(self):
        end = int(self.now())
        per = {s: sum(self.counts[s].values()) for s in range(end - 600, end) if s in self.counts}
        last = sum(per.get(s, 0) for s in range(end - 10, end))
        blocks = [sum(per.get(s, 0) for s in range(b, b + 10)) for b in range(end - 600, end - 10, 10) if b % 3600 >= 30]
        return last, (statistics.median(blocks) if blocks else 0)

    def summary(self):
        self._close_bursts()
        now = self.now()
        nxt = (int(now) // 3600 + 1) * 3600
        last10, typical10 = self.burst_ratio()
        recent = sorted([_pub(b) for b in list(self.bursts) + list(self.active.values()) if now - b["to"] <= 3600],
                        key=lambda b: -b["to"])[:25]
        tops = [{"utc": datetime.fromtimestamp(t, timezone.utc).strftime("%H:%M"), **v}
                for t, v in sorted(self.tops.items(), reverse=True)[:12]]
        watched_since = self.started + self.offset_s
        tops_watched = [t for t in range(int(watched_since // 3600 + 1) * 3600, int(now) - 10, 3600)]
        return {"status": self.status, "mode": self.mode, "expiries": self.exps,
                "options_watched": sum(len(v) for v in self.symbols.values()),
                "now": now, "next_top": nxt, "seconds_to_top": nxt - now,
                "warming_up": time.time() - self.started < 600,
                "last10": last10, "typical10": typical10, "series": self.series(180),
                "bursts": recent, "tops": tops, "tops_watched": len(tops_watched),
                "tops_with_herd": sum(1 for t in tops_watched if self.tops.get(t, {}).get("bursts")),
                "rv": {u: self.rv(u) for u in PERP}}


def _taker(m):
    return "buy" if m.get("buyer_role") == "taker" else "sell" if m.get("seller_role") == "taker" else ""


def _pub(b):
    return {"sym": b["sym"], "u": b["u"], "side": b["side"], "orders": b["orders"], "contracts": round(b["contracts"]),
            "seconds": round(b["to"] - b["from"], 2), "to": b["to"],
            "utc": datetime.fromtimestamp(b["from"], timezone.utc).strftime("%H:%M:%S"),
            "exact": b["exact"]}
