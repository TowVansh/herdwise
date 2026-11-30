"""Herdwise go/no-go analysis: the test fixed in NOTES.md (2026-11-21) before any herd time was recorded.

Reads the recorder's hourly files, rebuilds every option book from l2_updates (perps from l2_orderbook) and compares
each herd time T with its 6 control times (T -11, -7, -3, +3, +7, +11 min):
- flow: trades in [T, T+10 s) on the next daily expiry (strikes within 3% of spot), and on each perp;
- cost: the extra cost of selling or buying Q contracts of each leg at once vs 10 contracts, on the strangle
  (put nearest 2.5% below spot, call nearest 2.5% above) and the ATM straddle of that expiry, in % of the pair's
  premium; perps in % of mid. The worse of the books 1 s before and 1 s after T is used.
GO if, for one event type and group, (a) median flow ratio >= 3 and the day ratio >= 2 on at least 2 days, and
(b) the median extra cost at Q* >= 4% (options) or >= 0.05% (perps), for any structure and side.

Usage:  py analyze.py [--qstar 5000] [--out report]
        py analyze.py --test     (fake events every 5 minutes with controls at +-1..3 min, to test the code)
Writes  <out>/report.md, <out>/profile.png, <out>/probes.json
"""
import argparse
import glob
import gzip
import json
import os
import statistics
import zlib
from collections import defaultdict
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
Q_GRID = [1, 10, 50, 200, 1000, 5000, 20000, 50000]
CONTROL_MIN = [-11, -7, -3, 3, 7, 11]
FLOW_S, GRACE_S, PROFILE_S, GAP_S, STALE_S = 10, 2, 60, 5, 60
OPT_THRESHOLD, PERP_THRESHOLD = 0.04, 0.0005
UNDER = ("BTC", "ETH")
PERPS = ("BTCUSD", "ETHUSD")
US = 1_000_000
STRUCTS = ("strangle", "straddle")


def ts(us):
    return datetime.fromtimestamp(us / US, timezone.utc)


def fmt(us):
    return ts(us).strftime("%Y-%m-%d %H:%M:%S UTC")


def daily_expiry_after(T):
    e = datetime(T.year, T.month, T.day, 12, tzinfo=timezone.utc)
    return e + timedelta(days=1) if T >= e else e


def files():
    return sorted(glob.glob(os.path.join(DATA, "*", "*.jsonl.gz")))


def read_lines(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        try:
            for line in f:
                yield line
        except (EOFError, zlib.error, OSError):
            return  # the newest file is still being written


def clock_offset(path, n=5000):
    """Median (exchange timestamp - local receive time) in microseconds; the PC clock was 11 s behind on 2026-11-21."""
    d = []
    for line in read_lines(path):
        m = json.loads(line).get("m", {})
        x = m.get("timestamp")
        if isinstance(x, int) and x > 10 ** 15 and m.get("type") != "v2/ticker":
            d.append(x - json.loads(line)["r"])
            if len(d) >= n:
                break
    return int(statistics.median(d)) if d else 0


def data_span():
    """First and last message, in exchange time."""
    fs = files()
    off0, off1 = clock_offset(fs[0]), clock_offset(fs[-1])
    t0 = json.loads(next(read_lines(fs[0])))["r"] + off0
    st = json.load(open(os.path.join(DATA, "status.json"), encoding="utf-8"))
    last = st.get("last_message") or st["updated"]
    t1 = int(datetime.strptime(last, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc).timestamp() * US) + off1
    return t0, t1


# ---------------------------------------------------------------- events and probes
def build_events(t0, t1, test):
    events = []
    m = ts(t0).replace(second=0, microsecond=0) + timedelta(minutes=1)
    ctrl = [-3, -2, -1, 1, 2, 3] if test else CONTROL_MIN
    while m <= ts(t1):
        kinds = []
        if test:
            if m.minute % 5 == 0:
                kinds.append(("test", ("opt",) + PERPS))
        else:
            if m.minute == 0:
                kinds.append(("roll" if m.hour == 12 else "hour", ("opt",) + PERPS))
            if m.hour == 12 and m.minute == 55:
                kinds.append(("algotest", ("opt",) + PERPS))
            if m.hour == 13 and m.minute == 1:  # H2, added 2026-11-30: AlgoTest's crypto window opens 6:31 PM IST
                kinds.append(("algo_open", ("opt",) + PERPS))
            if m.minute in (15, 30, 45):
                kinds.append(("perp15", PERPS))
        T = int(m.timestamp() * US)
        first, last = T + min(ctrl) * 60 * US - US, T + max(ctrl) * 60 * US + (FLOW_S + GRACE_S) * US
        if first >= t0 and last <= t1:
            for kind, groups in kinds:
                events.append({"type": kind, "T": T, "groups": groups,
                               "exp": daily_expiry_after(m).strftime("%d%m%y"), "ctrl": ctrl})
        m += timedelta(minutes=1)
    return events


def make_probes(events):
    probes = []
    for i, e in enumerate(events):
        for k in [0] + e["ctrl"]:
            probes.append({"ev": i, "k": k, "tau": e["T"] + k * 60 * US, "groups": e["groups"], "exp": e["exp"],
                           "trades": defaultdict(int), "contracts": defaultdict(float),
                           "profile": {g: [0] * (2 * PROFILE_S) for g in UNDER + PERPS},
                           "range": {}, "spot": {}, "legs": {}, "snap": {}, "mid10": {}})
    return probes


# ---------------------------------------------------------------- books
class Books:
    def __init__(self):
        self.opt = {}      # symbol -> {"bids": {px: sz}, "asks": {px: sz}, "r": last update}
        self.perp = {}     # symbol -> {"bids": [(px, sz)], "asks": [(px, sz)], "r": ...}
        self.avail = defaultdict(set)   # (underlying, expiry) -> {(C/P, strike)}
        self.spot = {}

    def l2_update(self, r, m):
        s = m.get("symbol")
        if m.get("action") == "snapshot":
            self.opt[s] = {"bids": {float(p): float(q) for p, q in m.get("bids", [])},
                           "asks": {float(p): float(q) for p, q in m.get("asks", [])}, "r": r}
            p = s.split("-")
            if len(p) == 4:
                self.avail[(p[1], p[3])].add((p[0], float(p[2])))
            return
        b = self.opt.get(s)
        if b is None:
            return
        for side in ("bids", "asks"):
            book = b[side]
            for p, q in m.get(side, []):
                p, q = float(p), float(q)
                if q == 0:
                    book.pop(p, None)
                else:
                    book[p] = q
        b["r"] = r

    def l2_perp(self, r, m):
        def side(rows):
            return [(float(x["limit_price"]), float(x["size"])) for x in rows or []]
        self.perp[m.get("symbol")] = {"bids": side(m.get("buy")), "asks": side(m.get("sell")), "r": r}

    def levels(self, sym, now):
        if sym in self.perp:
            b = self.perp[sym]
            bids, asks = b["bids"], b["asks"]
        else:
            b = self.opt.get(sym)
            if b is None:
                return None
            bids = sorted(b["bids"].items(), reverse=True)
            asks = sorted(b["asks"].items())
        if not bids or not asks or now - b["r"] > STALE_S * US:
            return None
        return bids, asks

    def spot_of(self, u, now):
        if u in self.spot:
            return self.spot[u]
        lv = self.levels(u + "USD", now)
        return (lv[0][0][0] + lv[1][0][0]) / 2 if lv else None


def vwap(levels, q):
    got = cost = 0.0
    for px, sz in levels:
        take = min(sz, q - got)
        got += take
        cost += take * px
        if got >= q - 1e-9:
            return cost / got
    return None  # book too thin for q


def leg_metrics(lv, qs, full_book):
    # Options carry the full book, so running out of book is a real (infinite) cost; perps are cut at 50 levels.
    out_of_book = float("inf") if full_book else None
    bids, asks = lv
    mid = (bids[0][0] + asks[0][0]) / 2
    depth = sum(s for p, s in bids if p >= bids[0][0] * 0.99) + sum(s for p, s in asks if p <= asks[0][0] * 1.01)
    sell = {q: (out_of_book if (v := vwap(bids, q)) is None else mid - v) for q in qs}
    buy = {q: (out_of_book if (v := vwap(asks, q)) is None else v - mid) for q in qs}
    return {"mid": mid, "spread": asks[0][0] - bids[0][0], "depth1": depth, "sell": sell, "buy": buy}


def combine(legs, qs, base):
    """Extra cost of Q vs base contracts per leg, summed over legs, in % of the summed mid."""
    if any(x is None for x in legs):
        return None
    prem = sum(x["mid"] for x in legs)
    out = {"premium": prem, "spread": sum(x["spread"] for x in legs) / prem,
           "depth1": sum(x["depth1"] for x in legs)}
    for side in ("sell", "buy"):
        b = sum(x[side][base] for x in legs) if all(x[side][base] is not None for x in legs) else None
        out[side] = {q: (None if b is None or any(x[side][q] is None for x in legs)
                         else (sum(x[side][q] for x in legs) - b) / prem) for q in qs}
    return out


# ---------------------------------------------------------------- the pass
def run(qstar, test):
    t0, t1 = data_span()
    qs = sorted(set(Q_GRID + [qstar]))
    events = build_events(t0, t1, test)
    probes = make_probes(events)
    actions = []
    sec_index = defaultdict(list)
    for p in probes:
        actions += [(p["tau"] - US, 0, id(p), "before", p), (p["tau"] + US, 1, id(p), "after", p),
                    (p["tau"] + FLOW_S * US, 2, id(p), "mid10", p), (p["tau"] + (FLOW_S + GRACE_S) * US, 3, id(p), "end", p)]
        base = p["tau"] // US
        for s in range(-PROFILE_S, PROFILE_S):
            sec_index[base + s].append((p, s + PROFILE_S))
    actions.sort(key=lambda a: a[:3])
    books, ai, last_r, clock, gaps = Books(), 0, None, None, []

    def snap(p, which, now):
        res = {}
        if "opt" in p["groups"]:
            for u in UNDER:
                if which == "before":
                    spot = books.spot_of(u, now)
                    strikes = books.avail.get((u, p["exp"]), set())
                    if spot is None or not strikes:
                        continue
                    p["spot"][u], p["range"][u] = spot, (spot * 0.97, spot * 1.03)
                    puts = [k for c, k in strikes if c == "P"]
                    calls = [k for c, k in strikes if c == "C"]
                    both = sorted(set(puts) & set(calls))
                    if not puts or not calls or not both:
                        continue
                    kp = min(puts, key=lambda k: abs(k - spot * 0.975))
                    kc = min(calls, key=lambda k: abs(k - spot * 1.025))
                    ka = min(both, key=lambda k: abs(k - spot))
                    f = lambda c, k: f"{c}-{u}-{k:g}-{p['exp']}"
                    p["legs"][u] = {"strangle": [f("P", kp), f("C", kc)], "straddle": [f("C", ka), f("P", ka)]}
                for st, syms in p["legs"].get(u, {}).items():
                    legs = []
                    for s in syms:
                        lv = books.levels(s, now)
                        legs.append(leg_metrics(lv, qs, True) if lv else None)
                    res[f"{u} {st}"] = combine(legs, qs, 10)
        for g in PERPS:
            if g in p["groups"]:
                lv = books.levels(g, now)
                res[g] = combine([leg_metrics(lv, qs, False)], qs, 10) if lv else None
        p["snap"][which] = res

    def mid10(p, now):
        for name, syms in [(f"{u} {st}", s) for u in UNDER for st, s in p["legs"].get(u, {}).items()] + \
                          [(g, [g]) for g in PERPS if g in p["groups"]]:
            mids = []
            for s in syms:
                lv = books.levels(s, now)
                mids.append(None if not lv else (lv[0][0][0] + lv[1][0][0]) / 2)
            p["mid10"][name] = None if None in mids else sum(mids)

    for fi, path in enumerate(files()):
        for line in read_lines(path):
            if '"type":"l1_orderbook"' in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            m, r = o.get("m"), o.get("r")
            if m is None:
                continue
            x = m.get("timestamp")
            if not (isinstance(x, int) and x > 10 ** 15) or m.get("type") == "v2/ticker":
                x = None  # ticker timestamps lag the feed; other messages carry the exchange time
            if clock is None:
                if x is None:
                    continue
                clock = x
            if last_r is not None and r - last_r > GAP_S * US:
                gaps.append((clock, clock + (r - last_r)))
            last_r = r
            if x is not None and x > clock:
                clock = x
            while ai < len(actions) and actions[ai][0] <= clock:
                t_act, _, _, kind, p = actions[ai]
                if kind in ("before", "after"):
                    snap(p, kind, t_act)
                elif kind == "mid10":
                    mid10(p, t_act)
                else:
                    p["done"] = True
                ai += 1
            typ = m.get("type")
            if typ == "l2_updates":
                books.l2_update(clock, m)
            elif typ == "l2_orderbook":
                books.l2_perp(clock, m)
            elif typ == "v2/ticker":
                sym = m.get("symbol", "")
                if sym[:2] in ("C-", "P-") and m.get("spot_price"):
                    books.spot[sym.split("-")[1]] = float(m["spot_price"])
            elif typ == "all_trades":
                tsec = m.get("timestamp", 0) // US
                hits = sec_index.get(tsec)
                if not hits:
                    continue
                sym = m.get("symbol", "")
                size = float(m.get("size", 0))
                if sym in PERPS:
                    g, exp, strike = sym, None, None
                else:
                    parts = sym.split("-")
                    if len(parts) != 4 or parts[1] not in UNDER:
                        continue
                    g, exp, strike = parts[1], parts[3], float(parts[2])
                for p, off in hits:
                    if g in PERPS:
                        if g not in p["groups"]:
                            continue
                    elif "opt" not in p["groups"] or exp != p["exp"]:
                        continue
                    p["profile"][g][off] += 1
                    if PROFILE_S <= off < PROFILE_S + FLOW_S:
                        if g in UNDER:
                            lo, hi = p["range"].get(g, (None, None))
                            if lo is None or not lo <= strike <= hi:
                                continue
                        p["trades"][g] += 1
                        p["contracts"][g] += size
        print(f"read {fi + 1}/{len(files())}: {os.path.relpath(path, DATA)}", flush=True)

    for p in probes:
        a, b = p["tau"] - US, p["tau"] + (FLOW_S + GRACE_S) * US
        p["valid"] = p.get("done", False) and not any(x < b and y > a for x, y in gaps)
    return t0, t1, events, probes, gaps, qs


# ---------------------------------------------------------------- decision
def group_keys(groups):
    return ([f"{u} opt" for u in UNDER] if "opt" in groups else []) + [g for g in PERPS if g in groups]


def worst(p, name, side, q):
    vals = []
    for which in ("before", "after"):
        s = p["snap"].get(which, {}).get(name)
        if s and s[side].get(q) is not None:
            vals.append(s[side][q])
    return max(vals) if vals else None


def evaluate(events, probes, qstar):
    by_ev = defaultdict(dict)
    for p in probes:
        by_ev[p["ev"]][p["k"]] = p
    rows = []
    for etype in sorted({e["type"] for e in events}):
        for gk in group_keys(next(e for e in events if e["type"] == etype)["groups"]):
            g = gk.split()[0] if gk.endswith(" opt") else gk
            names = [f"{g} {st}" for st in STRUCTS] if gk.endswith(" opt") else [g]
            ratios, days = [], defaultdict(list)
            cost = defaultdict(list)       # (name, side) -> per-event worst extra cost at Q*
            cost_ctrl = defaultdict(list)
            depth_ratio, spread_ratio, move_ev, move_ctrl = [], [], [], []
            for i, e in enumerate(events):
                if e["type"] != etype:
                    continue
                p0 = by_ev[i].get(0)
                ctrls = [by_ev[i][k] for k in e["ctrl"] if by_ev[i].get(k) and by_ev[i][k]["valid"]]
                if not p0 or not p0["valid"] or len(ctrls) < 4:
                    continue
                if gk.endswith(" opt") and g not in p0["range"]:
                    continue
                ratio = (p0["trades"][g] + 1) / (statistics.median(c["trades"][g] for c in ctrls) + 1)
                ratios.append(ratio)
                days[ts(e["T"]).strftime("%Y-%m-%d")].append(ratio)
                for name in names:
                    for side in ("sell", "buy"):
                        v = worst(p0, name, side, qstar)
                        if v is not None:
                            cost[(name, side)].append(v)
                        for c in ctrls:
                            vc = worst(c, name, side, qstar)
                            if vc is not None:
                                cost_ctrl[(name, side)].append(vc)
                    b0 = p0["snap"].get("before", {}).get(name)
                    cb = [c["snap"].get("before", {}).get(name) for c in ctrls]
                    cb = [x for x in cb if x]
                    if b0 and cb:
                        depth_ratio.append(b0["depth1"] / max(statistics.median(x["depth1"] for x in cb), 1e-9))
                        spread_ratio.append(b0["spread"] / max(statistics.median(x["spread"] for x in cb), 1e-12))
                    m0, m10 = (b0 or {}).get("premium"), p0["mid10"].get(name)
                    if m0 and m10:
                        move_ev.append(abs(m10 / m0 - 1))
                    for c in ctrls:
                        cb0, cm = c["snap"].get("before", {}).get(name), c["mid10"].get(name)
                        if cb0 and cm:
                            move_ctrl.append(abs(cm / cb0["premium"] - 1))
            if not ratios:
                continue
            thr = OPT_THRESHOLD if gk.endswith(" opt") else PERP_THRESHOLD
            med_cost = {k: statistics.median(v) for k, v in cost.items() if v}
            best = max(med_cost.items(), key=lambda kv: kv[1]) if med_cost else (None, None)
            day_ratio = {d: statistics.median(v) for d, v in days.items()}
            a = statistics.median(ratios) >= 3 and sum(1 for v in day_ratio.values() if v >= 2) >= 2
            b = best[1] is not None and best[1] >= thr
            rows.append({
                "type": etype, "group": gk, "events": len(ratios), "days": len(days),
                "median_flow_ratio": statistics.median(ratios), "day_ratios": day_ratio,
                "days_ratio_ge_2": sum(1 for v in day_ratio.values() if v >= 2),
                "best_cost": best, "threshold": thr,
                "ctrl_cost": {f"{k[0]} {k[1]}": statistics.median(v) for k, v in cost_ctrl.items() if v},
                "event_cost": {f"{k[0]} {k[1]}": v for k, v in med_cost.items()},
                "depth_ratio": statistics.median(depth_ratio) if depth_ratio else None,
                "spread_ratio": statistics.median(spread_ratio) if spread_ratio else None,
                "move_event": statistics.median(move_ev) if move_ev else None,
                "move_ctrl": statistics.median(move_ctrl) if move_ctrl else None,
                "a": a, "b": b})
    return rows


def cost_curves(events, probes, qs):
    """Median extra cost per Q for each event type, structure and side: events vs controls."""
    out = defaultdict(lambda: defaultdict(list))
    etype = {i: e["type"] for i, e in enumerate(events)}
    for p in probes:
        if not p["valid"]:
            continue
        role = "event" if p["k"] == 0 else "control"
        for name in set(p["snap"].get("before", {})) | set(p["snap"].get("after", {})):
            for side in ("sell", "buy"):
                for q in qs:
                    v = worst(p, name, side, q)
                    if v is not None:
                        out[(etype[p["ev"]], name, side)][(role, q)].append(v)
    return {k: {kk: statistics.median(vv) for kk, vv in v.items()} for k, v in out.items()}


# ---------------------------------------------------------------- report
def pct(x, d=2):
    return "n/a" if x is None else f"{100 * x:.{d}f}%"


def write_report(out, t0, t1, events, probes, gaps, qs, qstar, rows, curves, test):
    os.makedirs(out, exist_ok=True)
    L = [f"# Herdwise go/no-go{' (TEST EVENTS, not the real test)' if test else ''}", "",
         f"Data: {fmt(t0)} to {fmt(t1)}. Gaps over {GAP_S} s: {len(gaps)}"
         + (" (" + ", ".join(f"{fmt(a)[11:19]}-{fmt(b)[11:19]} UTC" for a, b in gaps[:12]) + ")" if gaps else "") + ".",
         f"Crowd size Q* = {qstar:,} contracts per leg. Events found: "
         + ", ".join(f"{t} {sum(1 for e in events if e['type'] == t)}" for t in sorted({e['type'] for e in events})) + ".",
         "", "## Decision", ""]
    go = [r for r in rows if r["a"] and r["b"]]
    L.append(f"**{'GO' if go else 'NO-GO'}**: " + ("; ".join(f"{r['type']} / {r['group']}" for r in go) if go else
             "no event type and group passed both (a) synchronised flow and (b) material crowd cost."))
    L += ["", "| Event | Group | Events | Days | Median flow ratio | Days with ratio >= 2 | (a) | Worst median extra cost at Q* (event) | Same, controls | Threshold | (b) |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        name, val = r["best_cost"]
        lab = "n/a" if name is None else f"{pct(val)} ({name[0]}, {name[1]})"
        ctrl = r["ctrl_cost"].get(f"{name[0]} {name[1]}") if name else None
        L.append(f"| {r['type']} | {r['group']} | {r['events']} | {r['days']} | {r['median_flow_ratio']:.2f} | "
                 f"{r['days_ratio_ge_2']} | {'yes' if r['a'] else 'no'} | {lab} | {pct(ctrl)} | {pct(r['threshold'])} | {'yes' if r['b'] else 'no'} |")
    L += ["", "## Diagnostics (not part of the decision)", "",
          "| Event | Group | Depth within 1% of the best prices at T-1 s vs controls | Spread vs controls | Price move T-1 s to T+10 s (event / controls) |",
          "|---|---|---|---|---|"]
    for r in rows:
        dr = "n/a" if r["depth_ratio"] is None else f"{r['depth_ratio']:.2f}x"
        sr = "n/a" if r["spread_ratio"] is None else f"{r['spread_ratio']:.2f}x"
        L.append(f"| {r['type']} | {r['group']} | {dr} | {sr} | {pct(r['move_event'], 3)} / {pct(r['move_ctrl'], 3)} |")
    L += ["", "## Extra cost vs a 10-contract order, by crowd size (median; options in % of the pair's premium, perps in % of price)", ""]
    for (etype, name, side), d in sorted(curves.items()):
        L.append(f"- {etype}, {name}, {side}: " + ", ".join(
            f"{q:,}: {pct(d.get(('event', q)))} vs {pct(d.get(('control', q)))}" for q in qs))
    L += ["", "Rules: NOTES.md, section \"Go/no-go test\". A probe counts only with fresh books and no recording gap "
          "from 1 s before to 12 s after it; an event needs at least 4 valid controls. Flow ratio = (event trades + 1) / "
          "(median control trades + 1)."]
    with open(os.path.join(out, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    slim = [{k: v for k, v in p.items() if k != "profile"} for p in probes]
    with open(os.path.join(out, "probes.json"), "w", encoding="utf-8") as f:
        json.dump(slim, f, default=lambda o: dict(o) if isinstance(o, defaultdict) else str(o))


def write_profile(out, events, probes):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    types = [t for t in ("roll", "algotest", "algo_open", "hour", "test") if any(e["type"] == t for e in events)]
    if not types:
        return
    fig, axes = plt.subplots(len(types), 4, figsize=(16, 3.2 * len(types)), squeeze=False)
    x = list(range(-PROFILE_S, PROFILE_S))
    for ri, t in enumerate(types):
        evs = {i for i, e in enumerate(events) if e["type"] == t}
        for ci, g in enumerate(UNDER + PERPS):
            ax = axes[ri][ci]
            for role, col in (("event", "#c0392b"), ("control", "#7f8c8d")):
                rows = [p["profile"][g] for p in probes if p["ev"] in evs and p["valid"]
                        and (p["k"] == 0) == (role == "event")]
                if rows:
                    ax.plot(x, [sum(r[i] for r in rows) / len(rows) for i in range(len(x))], color=col,
                            lw=1.2, label=f"{role} ({len(rows)})")
            ax.axvline(0, color="#333", lw=0.6, ls=":")
            ax.set_title(f"{t}: {g}{' options, next daily' if g in UNDER else ''}", fontsize=9)
            ax.set_xlabel("seconds from T", fontsize=8)
            ax.set_ylabel("trades per second", fontsize=8)
            ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "profile.png"), dpi=110)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qstar", type=int, default=5000)
    ap.add_argument("--out", default=os.path.join(HERE, "report"))
    ap.add_argument("--test", action="store_true")
    a = ap.parse_args()
    t0, t1, events, probes, gaps, qs = run(a.qstar, a.test)
    rows = evaluate(events, probes, a.qstar)
    curves = cost_curves(events, probes, qs)
    write_report(a.out, t0, t1, events, probes, gaps, qs, a.qstar, rows, curves, a.test)
    write_profile(a.out, events, probes)
    print(open(os.path.join(a.out, "report.md"), encoding="utf-8").read())


if __name__ == "__main__":
    main()
