"""Live herd monitor: option trades per second on Delta's next daily expiry, from the public WebSocket (no API key).

Used by the demo's Live tab. Feed() starts one background thread that:
- picks BTC and ETH options of the next daily expiry with strikes within 3% of spot (REST tickers),
- subscribes to all_trades for them and counts trades per exchange second,
- re-picks every 30 minutes and after the 12:00 UTC expiry, and reconnects on any error.
"""
import asyncio
import json
import statistics
import threading
import time
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import aiohttp

REST = "https://api.india.delta.exchange"
WS = "wss://socket.india.delta.exchange"
KEEP_S = 900
BAND = 0.03


def next_daily_expiry(now):
    e = now.replace(hour=12, minute=0, second=0, microsecond=0)
    return e + timedelta(days=1) if now >= e else e


def pick_symbols():
    req = urllib.request.Request(REST + "/v2/tickers?contract_types=call_options,put_options",
                                 headers={"User-Agent": "herdwise-demo"})
    with urllib.request.urlopen(req, timeout=30) as r:
        tickers = json.load(r)["result"]
    exp = next_daily_expiry(datetime.now(timezone.utc)).strftime("%d%m%y")
    out = {}
    for u in ("BTC", "ETH"):
        rows = [t for t in tickers if t.get("symbol", "").split("-")[1:2] == [u] and t["symbol"].endswith("-" + exp)]
        spots = [float(t["spot_price"]) for t in rows if t.get("spot_price")]
        if spots:
            spot = statistics.median(spots)
            out[u] = sorted(t["symbol"] for t in rows if abs(float(t["strike_price"]) / spot - 1) <= BAND)
    return exp, out


class Feed:
    def __init__(self):
        self.counts = defaultdict(lambda: {"BTC": 0, "ETH": 0})
        self.lock = threading.Lock()
        self.status, self.exp, self.symbols, self.offset_s = "starting", None, {}, 0.0
        self.started = time.time()
        threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True).start()

    def now(self):
        """Exchange time in seconds (the PC clock can be off by several seconds)."""
        return time.time() + self.offset_s

    async def _run(self):
        while True:
            try:
                self.exp, self.symbols = await asyncio.to_thread(pick_symbols)
                syms = self.symbols.get("BTC", []) + self.symbols.get("ETH", [])
                picked = time.time()
                async with aiohttp.ClientSession() as s, s.ws_connect(WS, heartbeat=20, compress=15) as ws:
                    await ws.send_json({"type": "subscribe",
                                        "payload": {"channels": [{"name": "all_trades", "symbols": syms}]}})
                    self.status = f"live: {len(syms)} options, expiry {self.exp}"
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            break
                        m = json.loads(msg.data)
                        if m.get("type") == "all_trades" and isinstance(m.get("timestamp"), int):
                            ts = m["timestamp"] / 1e6
                            u = m.get("symbol", "--").split("-")[1]
                            with self.lock:
                                self.counts[int(ts)][u] += 1
                                for old in [k for k in self.counts if k < ts - KEEP_S]:
                                    del self.counts[old]
                            seen = ts - time.time()
                            self.offset_s = seen if self.offset_s == 0.0 else 0.9 * self.offset_s + 0.1 * seen
                        if time.time() - picked > 1800 or next_daily_expiry(datetime.now(timezone.utc)).strftime("%d%m%y") != self.exp:
                            break  # re-pick strikes and expiry
            except Exception as e:  # network blips must not end the demo
                self.status = f"reconnecting ({type(e).__name__})"
                await asyncio.sleep(5)

    def series(self, seconds=180):
        end = int(self.now())
        with self.lock:
            return [(s - end, self.counts[s]["BTC"] if s in self.counts else 0,
                     self.counts[s]["ETH"] if s in self.counts else 0) for s in range(end - seconds, end)]

    def burst(self):
        """Trades in the last 10 s vs the median 10 s of the last 10 minutes, skipping the 30 s after each :00."""
        end = int(self.now())
        with self.lock:
            per = {s: sum(self.counts[s].values()) for s in range(end - 600, end) if s in self.counts}
        last = sum(per.get(s, 0) for s in range(end - 10, end))
        blocks = [sum(per.get(s, 0) for s in range(b, b + 10)) for b in range(end - 600, end - 10, 10)
                  if b % 3600 >= 30]
        return last, (statistics.median(blocks) if blocks else 0)
