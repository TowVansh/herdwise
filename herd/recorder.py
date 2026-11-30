"""Record Delta Exchange India public order books and trades for the Herdwise go/no-go check.

Public WebSocket only, no API key, read-only.
- BTCUSD and ETHUSD perpetuals: l2_orderbook (top 50 levels, about every 3 s), l1_orderbook, all_trades,
  v2/ticker (1 per 15 s per symbol).
- BTC and ETH options: the 2 nearest expiries plus the nearest Friday expiry after them, strikes within 5% of spot:
  l2_updates (snapshot plus every change), l1_orderbook, all_trades, v2/ticker (1 per 15 s per symbol).
  The option list is re-picked at :20 and :50 past each hour, away from the round herd times; that also
  re-subscribes l2_updates so every book gets a fresh snapshot at least every 30 minutes.

Output:  data/<UTC date>/<UTC hour>.jsonl.gz, one line per message: {"r": receive time in microseconds, "m": message}
Status:  status.json (rewritten every minute) and events.log (connects, gaps, symbol changes, errors).
Stop:    create a file named STOP next to this script, or wait for --hours to pass.
Run:     pythonw recorder.py           (background, no window)
Test:    py recorder.py --smoke 90     (90-second run into data_smoke/, prints sizes and a per-day estimate)
"""
import argparse
import asyncio
import gzip
import json
import msvcrt
import os
import shutil
import statistics
import time
import traceback
from collections import Counter
from datetime import datetime, timezone

import aiohttp

REST = "https://api.india.delta.exchange"
WS_URL = "wss://socket.india.delta.exchange"
HERE = os.path.dirname(os.path.abspath(__file__))
PERPS = ["BTCUSD", "ETHUSD"]
UNDERLYINGS = ["BTC", "ETH"]
STRIKE_BAND = 0.05
TICKER_EVERY_S = 15
PERP_LEVELS = 50
REPICK_MINUTES = (20, 50)
SILENCE_RECONNECT_S = 30
MIN_FREE_GB = 15
FLUSH_EVERY_S = 5


def now_us():
    return time.time_ns() // 1000


def utc_iso(us=None):
    t = datetime.now(timezone.utc) if us is None else datetime.fromtimestamp(us / 1e6, timezone.utc)
    return t.strftime("%Y-%m-%d %H:%M:%S UTC")


def parse_expiry(code):
    # Delta India options expire at 12:00 UTC on the date in the symbol (ddmmyy).
    return datetime.strptime(code, "%d%m%y").replace(hour=12, tzinfo=timezone.utc)


def choose_options(tickers, now):
    """2 nearest expiries + first Friday expiry after them, strikes within STRIKE_BAND of spot."""
    chosen, meta = [], {}
    for u in UNDERLYINGS:
        rows, spots = [], []
        for t in tickers:
            p = t.get("symbol", "").split("-")
            if len(p) != 4 or p[1] != u or p[0] not in ("C", "P"):
                continue
            try:
                exp = parse_expiry(p[3])
                strike = float(t["strike_price"])
            except (KeyError, ValueError, TypeError):
                continue
            if exp <= now:
                continue
            rows.append((exp, strike, t["symbol"]))
            if t.get("spot_price"):
                spots.append(float(t["spot_price"]))
        if not rows or not spots:
            continue
        spot = statistics.median(spots)
        exps = sorted({r[0] for r in rows})
        pick = exps[:2]
        fridays = [e for e in exps[2:] if e.weekday() == 4]
        if fridays:
            pick.append(fridays[0])
        syms = [s for e, k, s in rows if e in pick and abs(k / spot - 1) <= STRIKE_BAND]
        chosen += syms
        meta[u] = {"spot": round(spot, 2), "expiries": [e.strftime("%d%m%y") for e in pick], "options": len(syms)}
    return sorted(chosen), meta


class Recorder:
    def __init__(self, out_dir, hours, smoke_s):
        self.out_dir = out_dir
        self.smoke_s = smoke_s
        self.t_start = time.time()
        self.t_end = self.t_start + (smoke_s if smoke_s else hours * 3600)
        self.options = []
        self.meta = {}
        self.fh, self.fh_key = None, None
        self.last_flush = time.time()
        self.last_ticker = {}
        self.count_min, self.count_all, self.bytes_in = Counter(), Counter(), Counter()
        self.bytes_written = 0
        self.last_msg_us = None
        self.gap_open = None  # (start_us, reason)
        self.gaps = []
        self.connected = False
        self.ws = None
        self.repick_done = set()
        self.stop = False
        os.makedirs(out_dir, exist_ok=True)
        self.events = open(os.path.join(out_dir, "events.log"), "a", encoding="utf-8")

    # ---------- bookkeeping ----------
    def event(self, text):
        self.events.write(f"{utc_iso()}  {text}\n")
        self.events.flush()

    def write_line(self, r_us, line):
        key = datetime.fromtimestamp(r_us / 1e6, timezone.utc).strftime("%Y-%m-%d/%H")
        if key != self.fh_key:
            if self.fh:
                self.fh.close()
            day, hour = key.split("/")
            os.makedirs(os.path.join(self.out_dir, day), exist_ok=True)
            self.fh = gzip.open(os.path.join(self.out_dir, day, f"{hour}.jsonl.gz"), "ab", compresslevel=6)
            self.fh_key = key
        b = line.encode("utf-8")
        self.fh.write(b)
        self.bytes_written += len(b)

    def flush(self):
        if self.fh:
            self.fh.flush()  # Z_SYNC_FLUSH: everything so far stays readable even if the process dies
        self.last_flush = time.time()

    def write_status(self):
        st = {
            "updated": utc_iso(),
            "started": utc_iso(int(self.t_start * 1e6)),
            "ends": utc_iso(int(self.t_end * 1e6)),
            "connected": self.connected,
            "last_message": utc_iso(self.last_msg_us) if self.last_msg_us else None,
            "symbols": {"perps": PERPS, "options": len(self.options), "meta": self.meta},
            "messages_last_minute": dict(self.count_min),
            "messages_total": dict(self.count_all),
            "raw_bytes_in": sum(self.bytes_in.values()),
            "uncompressed_bytes_written": self.bytes_written,
            "data_dir_gb": round(self.dir_bytes() / 1e9, 3),
            "gaps": [{"from": utc_iso(a), "to": utc_iso(b), "seconds": round((b - a) / 1e6), "why": w}
                     for a, b, w in self.gaps[-50:]],
            "open_gap": None if not self.gap_open else {"from": utc_iso(self.gap_open[0]), "why": self.gap_open[1]},
        }
        tmp = os.path.join(self.out_dir, "status.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, indent=1)
        os.replace(tmp, os.path.join(self.out_dir, "status.json"))
        self.count_min = Counter()

    def dir_bytes(self):
        total = 0
        for root, _, files in os.walk(self.out_dir):
            for n in files:
                try:
                    total += os.path.getsize(os.path.join(root, n))
                except OSError:
                    pass
        return total

    # ---------- symbols ----------
    async def pick(self, session):
        async with session.get(REST + "/v2/tickers", params={"contract_types": "call_options,put_options"},
                               timeout=aiohttp.ClientTimeout(total=40)) as r:
            r.raise_for_status()
            tickers = (await r.json())["result"]
        return choose_options(tickers, datetime.now(timezone.utc))

    def channels(self, perps, options):
        both = perps + options
        # Options get no l1: their books come from l2_updates and nothing reads option l1 (saves about a quarter of the disk).
        out = [{"name": "l1_orderbook", "symbols": perps},
               {"name": "all_trades", "symbols": both},
               {"name": "v2/ticker", "symbols": both}]
        if perps:
            out.append({"name": "l2_orderbook", "symbols": perps})
        if options:
            out.append({"name": "l2_updates", "symbols": options})
        return [c for c in out if c["symbols"]]

    async def send(self, kind, chans):
        if chans:
            await self.ws.send_json({"type": kind, "payload": {"channels": chans}})

    async def repick(self, session):
        try:
            new, meta = await self.pick(session)
        except Exception as e:  # keep the current list if REST fails
            self.event(f"re-pick failed, keeping {len(self.options)} options: {e!r}")
            return
        old = set(self.options)
        gone = sorted(old - set(new))
        added = sorted(set(new) - old)
        kept = sorted(old & set(new))
        await self.send("unsubscribe", self.channels([], gone))
        # Re-subscribing l2_updates on kept books forces a fresh snapshot (bounds any book error to 30 min).
        if kept:
            await self.send("unsubscribe", [{"name": "l2_updates", "symbols": kept}])
            await self.send("subscribe", [{"name": "l2_updates", "symbols": kept}])
        await self.send("subscribe", self.channels([], added))
        self.options, self.meta = sorted(new), meta
        self.event(f"re-pick: {len(new)} options (+{len(added)} -{len(gone)}), meta {json.dumps(meta)}")

    # ---------- messages ----------
    def handle(self, raw):
        r = now_us()
        self.last_msg_us = r
        if self.gap_open:
            a, why = self.gap_open
            self.gaps.append((a, r, why))
            self.event(f"gap closed: {round((r - a) / 1e6)} s ({why})")
            self.gap_open = None
        try:
            j = json.loads(raw)
        except ValueError:
            self.write_line(r, json.dumps({"r": r, "bad": raw[:2000]}) + "\n")
            return
        typ = j.get("type", "?")
        self.count_min[typ] += 1
        self.count_all[typ] += 1
        self.bytes_in[typ] += len(raw)
        if typ == "v2/ticker":
            sym = j.get("symbol")
            t = time.time()
            if t - self.last_ticker.get(sym, 0) < TICKER_EVERY_S:
                return
            self.last_ticker[sym] = t
        if typ == "l2_orderbook":
            for side in ("buy", "sell"):
                if isinstance(j.get(side), list):
                    j[side] = j[side][:PERP_LEVELS]
            self.write_line(r, json.dumps({"r": r, "m": j}, separators=(",", ":")) + "\n")
            return
        self.write_line(r, '{"r":%d,"m":%s}\n' % (r, raw))

    # ---------- main loop ----------
    def should_stop(self):
        if self.stop or time.time() >= self.t_end:
            return True
        if os.path.exists(os.path.join(HERE, "STOP")):
            self.event("STOP file found")
            return True
        return False

    async def housekeeping(self, session):
        last_status = 0
        last_disk = 0
        while not self.should_stop():
            await asyncio.sleep(1)
            t = time.time()
            if t - self.last_flush >= FLUSH_EVERY_S:
                self.flush()
            if t - last_status >= 60:
                last_status = t
                self.write_status()
            if t - last_disk >= 600:
                last_disk = t
                free_gb = shutil.disk_usage(self.out_dir).free / 1e9
                if free_gb < MIN_FREE_GB:
                    self.event(f"stopping: only {free_gb:.1f} GB free")
                    self.stop = True
            now = datetime.now(timezone.utc)
            slot = (now.strftime("%Y%m%d%H"), now.minute)
            try:
                if self.connected and now.minute in REPICK_MINUTES and slot not in self.repick_done:
                    self.repick_done.add(slot)
                    await self.repick(session)
                if self.connected and self.last_msg_us and now_us() - self.last_msg_us > SILENCE_RECONNECT_S * 1e6:
                    self.event(f"no message for {SILENCE_RECONNECT_S} s, reconnecting")
                    await self.ws.close()
            except Exception as e:  # a socket dying mid re-pick must not stop the recorder
                self.event(f"housekeeping error: {type(e).__name__}: {e}"[:300])
        if self.ws is not None and not self.ws.closed:
            await self.ws.close()

    async def stream(self, session):
        backoff = 1
        while not self.should_stop():
            t_conn = time.time()
            try:
                if not self.options:
                    self.options, self.meta = await self.pick(session)
                    self.event(f"picked {len(self.options)} options, meta {json.dumps(self.meta)}")
                async with session.ws_connect(WS_URL, heartbeat=20, compress=15, max_msg_size=0) as ws:
                    self.ws = ws
                    await self.send("subscribe", self.channels(PERPS, self.options))
                    self.connected = True
                    self.event(f"connected, subscribed {len(PERPS)} perps + {len(self.options)} options")
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            self.handle(msg.data)
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
                        if self.should_stop():
                            break
                reason = "socket closed"
            except Exception as e:
                reason = f"{type(e).__name__}: {e}"[:300]
            self.connected = False
            if self.should_stop():
                break
            if not self.gap_open:
                self.gap_open = (self.last_msg_us or now_us(), reason)
                self.event(f"disconnected: {reason}")
            if time.time() - t_conn > 60:
                backoff = 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    async def run(self):
        self.event(f"start (pid {os.getpid()}), ends {utc_iso(int(self.t_end * 1e6))}")
        async with aiohttp.ClientSession() as session:
            await asyncio.gather(self.stream(session), self.housekeeping(session))
        self.flush()
        self.write_status()
        if self.fh:
            self.fh.close()
        self.event("stopped")


def smoke_report(rec, secs):
    gz = 0
    for root, _, files in os.walk(rec.out_dir):
        gz += sum(os.path.getsize(os.path.join(root, n)) for n in files if n.endswith(".gz"))
    per_day = 86400 / secs
    print("options:", len(rec.options), json.dumps(rec.meta))
    for k, v in sorted(rec.count_all.items()):
        print(f"  {k:22s} {v:7d} msgs  {rec.bytes_in[k] / 1e6:8.2f} MB raw")
    print(f"raw in {sum(rec.bytes_in.values()) / 1e6:.2f} MB, written {rec.bytes_written / 1e6:.2f} MB, gzip on disk {gz / 1e6:.2f} MB")
    print(f"estimate per day: raw in {sum(rec.bytes_in.values()) * per_day / 1e9:.1f} GB, disk {gz * per_day / 1e9:.2f} GB")
    print("gaps:", rec.gaps, "open gap:", rec.gap_open)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=168.0)
    ap.add_argument("--smoke", type=int, default=0)
    a = ap.parse_args()
    out_dir = os.path.join(HERE, "data_smoke" if a.smoke else "data")
    os.makedirs(out_dir, exist_ok=True)
    lock = open(os.path.join(out_dir, "recorder.lock"), "a+")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        print("another recorder is already writing to", out_dir)
        return
    rec = Recorder(out_dir, a.hours, a.smoke)
    try:
        asyncio.run(rec.run())
    except Exception:
        rec.event("crashed:\n" + traceback.format_exc())
        raise
    if a.smoke:
        smoke_report(rec, a.smoke)


if __name__ == "__main__":
    main()
