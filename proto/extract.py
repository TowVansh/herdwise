"""Herdwise prototype, step 1: one pass over the recorder's files, producing the tables the prototype uses.

Reuses the book rebuild and book walk of herd/analyze.py (same clock handling: Delta's timestamps, not the PC clock).

Writes proto/data/:
  impact_rows.parquet  one row per (minute M, underlying, structure): the books 60 s before M ("now") and at M ("fire")
  books.jsonl.gz       full leg books every second from M-1 s to M+25 s, for M on the hour and the half hour
  trades.parquet       every option and perp trade (exchange time, symbol, size, price)
  perp_mid.parquet     perp mid prices (from l2_orderbook, about every 3 s)

Usage: py extract.py      (about 10 minutes per day of data)
"""
import gzip
import json
import os
import sys
from datetime import timedelta

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "herd"))
import analyze as A  # noqa: E402

OUT = os.path.join(HERE, "data")
US = A.US
LEAD_S = 60                 # the card and router decide 60 s before the firing
BOOK_SECS = range(-1, 26)   # seconds around M kept for the router replay
TOP_LEVELS = 40


def pick_legs(books, u, exp, now):
    spot = books.spot_of(u, now)
    strikes = books.avail.get((u, exp), set())
    if spot is None or not strikes:
        return spot, None
    puts = [k for c, k in strikes if c == "P"]
    calls = [k for c, k in strikes if c == "C"]
    both = sorted(set(puts) & set(calls))
    if not puts or not calls or not both:
        return spot, None
    kp = min(puts, key=lambda k: abs(k - spot * 0.975))
    kc = min(calls, key=lambda k: abs(k - spot * 1.025))
    ka = min(both, key=lambda k: abs(k - spot))
    f = lambda c, k: f"{c}-{u}-{k:g}-{exp}"  # noqa: E731
    return spot, {"strangle": [f("P", kp), f("C", kc)], "straddle": [f("C", ka), f("P", ka)]}


def snapshot(books, syms, now, qs):
    """Combined cost curve of the legs plus the depth of the thinnest leg at the top 1, 5 and 10 levels."""
    legs, extra = [], {}
    for s in syms:
        lv = books.levels(s, now)
        if not lv:
            return None
        legs.append(A.leg_metrics(lv, qs, True))
        for side, rows in (("bid", lv[0]), ("ask", lv[1])):
            for k in (1, 5, 10):
                d = sum(sz for _, sz in rows[:k])
                key = f"{side}_top{k}"
                extra[key] = d if key not in extra else min(extra[key], d)
    c = A.combine(legs, qs, 10)
    return None if c is None else (c, extra)


def main():
    os.makedirs(OUT, exist_ok=True)
    qs = A.Q_GRID
    t0, t1 = A.data_span()
    actions = []
    M = A.ts(t0).replace(second=0, microsecond=0) + timedelta(minutes=2)
    while int(M.timestamp() * US) + 30 * US <= t1:
        Mu = int(M.timestamp() * US)
        actions.append((Mu - LEAD_S * US, 0, "now", Mu))
        actions.append((Mu, 1, "fire", Mu))
        if M.minute in (0, 30):
            actions += [(Mu + k * US, 2, "book", (Mu, k)) for k in BOOK_SECS]
        M += timedelta(minutes=1)
    actions.sort(key=lambda a: a[:2])

    books, ai, last_r, clock, gaps = A.Books(), 0, None, None, []
    probes, trades, mids = {}, [], []
    book_out = gzip.open(os.path.join(OUT, "books.jsonl.gz"), "wt", encoding="utf-8")

    def act(t_act, kind, arg):
        if kind == "now":
            Mu = arg
            exp = A.daily_expiry_after(A.ts(Mu)).strftime("%d%m%y")
            p = probes[Mu] = {"exp": exp, "legs": {}, "spot": {}, "now": {}, "fire": {}}
            for u in A.UNDER:
                spot, legs = pick_legs(books, u, exp, t_act)
                if legs:
                    p["spot"][u], p["legs"][u] = spot, legs
                    for st, syms in legs.items():
                        p["now"][(u, st)] = snapshot(books, syms, t_act, qs)
        elif kind == "fire":
            p = probes.get(arg)
            if p:
                for u, legs in p["legs"].items():
                    for st, syms in legs.items():
                        p["fire"][(u, st)] = snapshot(books, syms, t_act, qs)
        else:
            Mu, k = arg
            p = probes.get(Mu)
            if not p:
                return
            for u, legs in p["legs"].items():
                for st, syms in legs.items():
                    for s in syms:
                        lv = books.levels(s, t_act)
                        if lv:
                            book_out.write(json.dumps({"M": Mu, "k": k, "u": u, "st": st, "sym": s,
                                                       "bids": lv[0][:TOP_LEVELS], "asks": lv[1][:TOP_LEVELS]}) + "\n")

    fs = A.files()
    for fi, path in enumerate(fs):
        for line in A.read_lines(path):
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
                x = None
            if clock is None:
                if x is None:
                    continue
                clock = x
            if last_r is not None and r - last_r > A.GAP_S * US:
                gaps.append((clock, clock + (r - last_r)))
            last_r = r
            if x is not None and x > clock:
                clock = x
            while ai < len(actions) and actions[ai][0] <= clock:
                act(actions[ai][0], actions[ai][2], actions[ai][3])
                ai += 1
            typ = m.get("type")
            if typ == "l2_updates":
                books.l2_update(clock, m)
            elif typ == "l2_orderbook":
                books.l2_perp(clock, m)
                b = books.perp.get(m.get("symbol"))
                if b and b["bids"] and b["asks"]:
                    mids.append((clock, m.get("symbol"), (b["bids"][0][0] + b["asks"][0][0]) / 2))
            elif typ == "v2/ticker":
                sym = m.get("symbol", "")
                if sym[:2] in ("C-", "P-") and m.get("spot_price"):
                    books.spot[sym.split("-")[1]] = float(m["spot_price"])
            elif typ == "all_trades":
                sym = m.get("symbol", "")
                if sym in A.PERPS or (sym[:2] in ("C-", "P-") and sym.split("-")[1] in A.UNDER):
                    taker = "buy" if m.get("buyer_role") == "taker" else "sell" if m.get("seller_role") == "taker" else ""
                    trades.append((m.get("timestamp", 0), sym, float(m.get("size", 0)), float(m.get("price", 0)), taker))
        print(f"read {fi + 1}/{len(fs)}: {os.path.relpath(path, A.DATA)}", flush=True)
    book_out.close()

    rows = []
    for Mu, p in probes.items():
        a, b = Mu - (LEAD_S + 1) * US, Mu + US
        if any(x < b and y > a for x, y in gaps):
            continue
        T = A.ts(Mu)
        exp_dt = A.daily_expiry_after(T)
        for (u, st), now in p["now"].items():
            fire = p["fire"].get((u, st))
            if not now or not fire:
                continue
            (cn, en), (cf, ef) = now, fire
            row = {"M": Mu, "day": T.strftime("%Y-%m-%d"), "hour": T.hour, "minute": T.minute, "u": u, "st": st,
                   "exp": p["exp"], "hours_to_exp": (exp_dt - T).total_seconds() / 3600, "spot": p["spot"][u],
                   "premium_now": cn["premium"], "spread_now": cn["spread"], "depth1_now": cn["depth1"],
                   "premium_fire": cf["premium"], "spread_fire": cf["spread"], "depth1_fire": cf["depth1"]}
            row.update({f"{k}_now": v for k, v in en.items()})
            row.update({f"{k}_fire": v for k, v in ef.items()})
            for side in ("sell", "buy"):
                for q in qs:
                    row[f"now_{side}_{q}"] = cn[side][q]
                    row[f"fire_{side}_{q}"] = cf[side][q]
            rows.append(row)
    pd.DataFrame(rows).to_parquet(os.path.join(OUT, "impact_rows.parquet"))
    pd.DataFrame(trades, columns=["t", "sym", "size", "price", "taker"]).to_parquet(os.path.join(OUT, "trades.parquet"))
    pd.DataFrame(mids, columns=["t", "sym", "mid"]).to_parquet(os.path.join(OUT, "perp_mid.parquet"))
    json.dump({"t0": t0, "t1": t1, "gaps": gaps}, open(os.path.join(OUT, "span.json"), "w"))
    print(f"rows {len(rows)}, trades {len(trades)}, perp mids {len(mids)}, gaps {len(gaps)}")


if __name__ == "__main__":
    main()
