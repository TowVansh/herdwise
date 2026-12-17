"""Guardian's decision: PLACE, RESIZE, HEDGE or BLOCK an order that is about to go out with a herd.

Inputs: the trader's order, the crowd sending the same order at the same second, the trader's cost limit, and live
Delta data (books, greeks, the herd monitor). The impact model (model.py) prices the crowd; the rules below turn the
prices into a plan. The rules are fixed and auditable on purpose: the AI estimates, the rules decide what is sent.

The cost limit L is a share of the structure's premium. In price terms the pair may give up L x premium from the
fair price (the legs' mids). Each leg gets its own half-spread plus an equal share of what is left, and every order
is a limit order at that price, immediate or cancel, so the pair never pays more than L when both legs fill.

A clip is the part of the crowd sent at one moment. Clips go 5 s apart so the book can refill (the replay in
proto/router.py assumes 5 s), at most 5 clips (20 s), and every member gets the same share of every clip.

  PLACE   the whole crowd fits inside the limit (model P90, and both legs' books): send everything now.
  RESIZE  it doesn't: send the share that fits now (capacity / crowd), the rest in later clips or not at all.
  HEDGE   the legs can't fill evenly and the trader chose "fill each leg, hedge the gap": each leg goes at its own
          pace and the leftover delta is flattened on the perpetual, whose book absorbs it at almost no cost.
  BLOCK   no two-sided market, the spread alone breaks the limit, or the crowd needs more than 5 clips.
"""
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from .model import fillable_within, leg_mid, next_top_of_hour

CLIP_GAP_S, MAX_CLIPS = 5, 5
MIN_SHARE = 1 / MAX_CLIPS
ICEBERG_S, ICEBERG_TIPS = 20, 5   # the rest waits in the book up to 20 s, shown a fifth at a time


@dataclass
class OrderIn:
    u: str = "ETH"
    structure: str = "strangle"
    side: str = "sell"
    size: int = 100            # the trader's own contracts per leg
    copies: int = 400          # other subscribers sending the same order at the same second
    copy_size: int = 50        # their average contracts per leg
    timing: str = "herd"       # "herd": fires with the strategy at the top of the hour; "now": on its own, right now
    max_cost_pct: float = 3.0  # most the trader will pay vs the fair price (mid), % of premium
    rest: str = "slice"        # the part over capacity: "slice" into later clips, "iceberg" (rests in the book), "drop"
    legs: str = "equal"        # legs that can't fill evenly: "equal" (resize both) or "hedge" (fill each, hedge the gap)
    width_pct: float = 2.5     # strangle: strikes this far from spot
    expiry: str | None = None  # ddmmyy; default: the next daily expiry with an hour left
    depth_pct: float = 100.0   # market scenario: share of today's live depth left (100 = the live book as it is)
    thin: str = "both"         # which legs the scenario thins: "both", "call" or "put"

    def clean(self):
        self.u = self.u if self.u in ("BTC", "ETH") else "ETH"
        self.structure = self.structure if self.structure in ("strangle", "straddle") else "strangle"
        self.side = self.side if self.side in ("sell", "buy") else "sell"
        self.size = int(min(max(int(self.size), 1), 2000))
        self.copies = int(min(max(int(self.copies), 0), 20000))
        self.copy_size = int(min(max(int(self.copy_size), 1), 5000))
        self.timing = self.timing if self.timing in ("herd", "now") else "herd"
        self.max_cost_pct = float(min(max(float(self.max_cost_pct), 0.1), 50.0))
        self.rest = self.rest if self.rest in ("slice", "iceberg", "drop") else "slice"
        self.legs = self.legs if self.legs in ("equal", "hedge") else "equal"
        self.width_pct = float(min(max(float(self.width_pct), 0.5), 10.0))
        self.depth_pct = float(min(max(float(self.depth_pct), 1.0), 100.0))
        self.thin = self.thin if self.thin in ("both", "call", "put") else "both"
        self.expiry = self.expiry or None
        return self


def scale_depth(snap, pct_left, thin="both"):
    """Market scenario: the live book with only pct_left % of its depth on the chosen legs (a thin, stressed book,
    or one side's market maker pulling quotes)."""
    if pct_left >= 99.999:
        return snap
    f = pct_left / 100
    for leg in snap.legs:
        if thin == "both" or (thin == "call") == (leg.cp == "C"):
            leg.bids = [(p, s * f) for p, s in leg.bids]
            leg.asks = [(p, s * f) for p, s in leg.asks]
    return snap


def pct(x, d=2):
    return "n/a" if x is None or not math.isfinite(x) else f"{x * 100:.{d}f}%"


def fmt_n(x):
    return f"{int(round(x)):,}"


def allowances(snap, L):
    """Price each leg may give up from its mid: its half-spread plus an equal share of the rest of the budget."""
    mids = [leg_mid(leg) for leg in snap.legs]
    if any(m is None for m in mids):
        return None, None
    budget = L * sum(mids)
    half = [(leg.asks[0][0] - leg.bids[0][0]) / 2 for leg in snap.legs]
    rest = budget - sum(half)
    if rest < 0:
        return None, rest
    return [h + rest / len(half) for h in half], rest


def limit_prices(snap, side, allow):
    return [leg_mid(leg) - a if side == "sell" else leg_mid(leg) + a for leg, a in zip(snap.legs, allow)]


async def decide(o: OrderIn, market, impact, feed):
    o.clean()
    L = o.max_cost_pct / 100
    snap = scale_depth(await market.snapshot(o.u, o.structure, o.width_pct, o.expiry), o.depth_pct, o.thin)
    now = datetime.fromtimestamp(feed.now(), timezone.utc) if feed else datetime.now(timezone.utc)
    fire_at = next_top_of_hour(now) if o.timing == "herd" else now
    rv = feed.rv(o.u) if feed else (float("nan"), float("nan"))
    syms = [leg.symbol for leg in snap.legs]
    live_herds = feed.herd_now(o.u, syms) if feed else []

    # -------------------------------------------------- the crowd
    if o.timing == "herd":
        crowd_others = o.copies * o.copy_size
    else:  # on its own: the only crowd is a herd the monitor sees hitting these legs right now, on the same side
        per_leg = {}
        for b in live_herds:
            if b["side"] == o.side:
                per_leg[b["sym"]] = per_leg.get(b["sym"], 0) + b["contracts"]
        crowd_others = int(max(per_leg.values(), default=0))
    Q = crowd_others + o.size
    members = (o.copies + 1) if o.timing == "herd" else 1

    # -------------------------------------------------- prices (the model) and limits (the rules)
    grid = sorted({int(round(10 ** (i / 20))) for i in range(0, 121)} | {Q, o.size})
    curve = impact.curve(snap, o.side, grid, fire_at, rv)
    state = curve["state"] if curve else None
    point = next((p for p in curve["points"] if p["q"] == Q), None) if curve else None
    alone = next((p for p in curve["points"] if p["q"] == o.size), None) if curve else None
    base = curve["base"] if curve else None
    cap_model = impact.capacity(snap, o.side, L, fire_at, rv) if curve else 0
    allow, left = allowances(snap, L)
    if allow:
        lims = limit_prices(snap, o.side, allow)
        book_caps = [fillable_within(leg.bids if o.side == "sell" else leg.asks, lim, o.side)
                     for leg, lim in zip(snap.legs, lims)]
    else:
        lims, book_caps = [None] * len(snap.legs), [0] * len(snap.legs)
    cap_leg = [min(cap_model, c) for c in book_caps]   # per leg: inside the model's P90 and the leg's price limit
    cap = min(cap_leg) if cap_leg else 0
    last = impact.last_member_cost(snap, o.side, Q, state) if state else None
    allow_pct = [a / leg_mid(leg) for a, leg in zip(allow, snap.legs)] if allow else [None] * len(snap.legs)

    numbers = {"crowd": Q, "members": members, "crowd_others": crowd_others, "limit": L, "base": base,
               "cost_p10": point and point["p10"], "cost_p50": point and point["p50"], "cost_p90": point and point["p90"],
               "over_book": bool(point and point["over"]), "walk": point and point["walk"],
               "alone_p50": alone and alone["p50"], "last_member": last, "capacity_model": cap_model,
               "capacity_legs": book_caps, "capacity": cap, "limit_prices": lims, "limit_pct": allow_pct,
               "fire_at": fire_at.isoformat(), "hours_to_exp": curve and round(curve["hours_to_exp"], 2),
               "rv": [None if x != x else x for x in rv]}

    if not point or point["over"]:
        over_txt = "the crowd is more than the whole visible book holds"
    else:
        over_txt = (f"the model expects {pct(point['p50'])} of premium vs fair price on average (P10-P90 "
                    f"{pct(point['p10'])}-{pct(point['p90'])})")
        if last is not None and math.isfinite(last) and last > L:
            over_txt += f", and the last copies would fill {pct(last)} away"
    gap_txt = (f"Sent at once, the last copies would pay {pct(last)} vs {pct(base)} for the first: "
               f"{(last - base) * 100:.2f} points more for the same trade."
               if last is not None and base is not None and math.isfinite(last) and last - base >= 0.0005 else None)

    # -------------------------------------------------- the rules
    if state is None:
        missing = [leg.symbol for leg in snap.legs if leg_mid(leg) is None]
        decision, headline = "BLOCK", "No fair price on Delta right now"
        why = [f"{', '.join(missing) or 'A leg'} has no two-sided book, so nobody can say what a fair fill is. "
               "Guardian never sends into an empty book."]
        actions = [_block_action()]
    elif allow is None:
        decision, headline = "BLOCK", "The spread alone breaks your limit"
        why = [f"Just crossing the bid-ask spread costs {pct(base)} of premium vs fair price "
               f"(the legs' spreads add up to {pct(state['spread'])} of premium). Your limit is {pct(L)}.",
               "Raise the limit, or trade a structure with tighter markets: a straddle, or BTC."]
        actions = [_block_action()]
    elif point and not point["over"] and point["p90"] <= L and min(book_caps) >= Q:
        decision, headline = "PLACE", "Send it: the book can take the whole crowd"
        why = [f"{fmt_n(Q)} contracts per leg go out at once ({members:,} order{'s' if members != 1 else ''}): "
               f"{over_txt}. Your limit is {pct(L)}.",
               f"Capacity inside your limit is {fmt_n(cap)} contracts per leg, so this uses {Q / max(cap, 1):.0%} of it."]
        if gap_txt and members > 1:
            why.append(gap_txt + " Guardian gives every copy the same average price instead.")
        actions = [_order(leg, o.side, o.size, 0, a, lim) for leg, a, lim in zip(snap.legs, allow_pct, lims)]
    else:
        # Each leg's own book, inside its own price limit. The pair model is ruled by the thinner leg, so when the legs
        # are uneven only the books can say how much the deep leg could take on its own.
        share_legs = [min(1.0, c / Q) for c in book_caps]
        uneven = max(share_legs) >= MIN_SHARE and max(book_caps) > 1.25 * max(min(book_caps), 1e-9)
        if o.legs == "hedge" and uneven:
            decision = "HEDGE"
            thin = min(range(len(snap.legs)), key=lambda i: book_caps[i])
            deep = max(range(len(snap.legs)), key=lambda i: book_caps[i])
            headline = "Fill each leg at its own pace, hedge the gap on the perpetual"
            actions = _clips(snap, o, Q, book_caps, allow_pct, lims)
            fills = planned_fills(actions, snap)
            h = expected_hedge(snap, o.side, fills)
            why = [f"At {fmt_n(Q)} contracts per leg {over_txt}. Your limit is {pct(L)}.",
                   f"The legs are uneven: inside your limit {snap.legs[thin].symbol} takes {fmt_n(book_caps[thin])} "
                   f"contracts at a time, {snap.legs[deep].symbol} takes {fmt_n(book_caps[deep])}. Holding the deep leg "
                   f"back to match the thin one would waste it.",
                   f"Each leg fills what its own book allows: you get {fills[deep]} of {snap.legs[deep].symbol} and "
                   f"{fills[thin]} of {snap.legs[thin].symbol}. The unmatched part carries delta, so Guardian "
                   f"{'buys' if h > 0 else 'sells'} about {abs(h)} {snap.perp_symbol} to flatten it; that book takes it at "
                   f"almost no cost. Nobody is left holding one leg naked."]
            actions.append({"kind": "hedge", "symbol": snap.perp_symbol, "size": abs(h),
                            "side": "buy" if h > 0 else "sell",
                            "text": f"Hedge: {'buy' if h > 0 else 'sell'} ~{abs(h)} {snap.perp_symbol} once the legs have "
                                    f"filled, sized on the real fills"})
        elif cap > 0 and cap >= Q * MIN_SHARE - 1e-9:
            decision = "RESIZE"
            clips = math.ceil(Q / cap - 1e-9)
            now_q = min(o.size, max(1, math.floor(o.size * cap / Q)))
            headline = (f"Resize: send {cap / Q:.0%} of every copy now" +
                        (f", the rest in {clips - 1} more clip{'s' if clips > 2 else ''}" if o.rest == "slice" and clips > 1
                         else ", the rest waits in the book as an iceberg" if o.rest == "iceberg" else ", drop the rest"))
            why = [f"At {fmt_n(Q)} contracts per leg {over_txt}. Your limit is {pct(L)}.",
                   f"Inside your limit the book takes {fmt_n(cap)} contracts per leg at a time. Every copy gets the "
                   f"same share, so you send {now_q} of your {o.size} now.",
                   (f"The rest follows in clips {CLIP_GAP_S} s apart, so the book can refill. Each clip is a limit "
                    f"order inside your limit; what doesn't fill is cancelled, never chased." if o.rest == "slice" else
                    ICEBERG_WHY if o.rest == "iceberg" else
                    "You chose to drop the part over capacity: it is cancelled, not sent later.")]
            if gap_txt:
                why.append(gap_txt)
            actions = _clips(snap, o, Q, [cap] * len(snap.legs), allow_pct, lims)
        else:
            decision, headline = "BLOCK", "Over capacity: skip this firing"
            why = [f"At {fmt_n(Q)} contracts per leg {over_txt}. Your limit is {pct(L)}.",
                   (f"Inside your limit the book takes only {fmt_n(cap)} contracts per leg at a time. The crowd is "
                    f"{Q / cap:.1f}x that: more than {MAX_CLIPS} clips in 20 s could fill." if cap > 0 else
                    "Inside your limit one of the legs has nothing to trade against right now."),
                   "Guardian skips this firing for every copy rather than fill the last ones at a bad price. The "
                   "strategy card shows 'capacity full' until the crowd or the book changes."]
            if gap_txt:
                why.append(gap_txt)
            actions = [_block_action()]

    numbers["expected_hedge"] = expected_hedge(snap, o.side, planned_fills(actions, snap)) if decision == "HEDGE" else 0
    fees = [await market.fee(leg.symbol) for leg in snap.legs]
    result = {"order": asdict(o), "decision": decision, "headline": headline, "why": why, "actions": actions,
              "numbers": numbers, "detected": _detected(snap, state, feed, live_herds, fire_at, now),
              "value": _value(o, snap, state, point, cap, Q, L, curve, decision, fees),
              "legs": [_leg_view(leg, lim, a) for leg, lim, a in zip(snap.legs, lims, allow_pct)],
              "perp": {"symbol": snap.perp_symbol, "mid": snap.perp_mid, "product_id": snap.perp_product_id},
              "spot": snap.spot, "expiry": snap.expiry.isoformat(),
              "curve": [{k: p[k] for k in ("q", "walk", "p10", "p50", "p90", "over")} for p in curve["points"]]
              if curve else [],
              "model": {"name": "LightGBM quantile impact model (P10, P50, P90)",
                        "trained_on": "Delta's recorded order books and trades (proto/impact.py)",
                        "check": impact.metrics.get("all", {}), "test": impact.metrics.get("test")},
              "taken_at": snap.taken_at}
    return result, snap


def planned_fills(actions, snap):
    return [sum(a["size"] for a in actions if a["kind"] == "order" and a["symbol"] == leg.symbol) for leg in snap.legs]


def gap_delta(legs, side, fills):
    """Delta (in the underlying) of the unmatched part of the legs: what is left once the smaller fill is paired off."""
    m = min(fills) if fills else 0
    sign = -1 if side == "sell" else 1
    return sum(sign * (f - m) * leg.delta * leg.contract_value for leg, f in zip(legs, fills))


def expected_hedge(snap, side, fills):
    """Perpetual contracts that flatten the gap: positive = buy."""
    return int(round(-gap_delta(snap.legs, side, fills) / snap.perp_contract_value))


def _block_action():
    return {"kind": "block", "text": "No order is sent. Nothing is filled, and no margin is used."}


def _order(leg, side, size, at_s, allow_pct, limit_price, clip=1):
    return {"kind": "order", "symbol": leg.symbol, "side": side, "size": int(size), "at_s": at_s, "clip": clip,
            "allow_pct": allow_pct, "limit_price": limit_price,
            "text": f"{side.title()} {int(size)} {leg.symbol}, limit {allow_pct * 100:.2f}% from fair price, "
                    f"immediate or cancel, " + ("now" if at_s == 0 else f"at +{at_s} s")}


ICEBERG_WHY = (f"The rest waits in the book as an iceberg: a post-only limit order no worse than your limit, showing "
               f"a fifth of it at a time and refreshed as it fills, for up to {ICEBERG_S} s. It pays no spread and hides "
               f"the crowd's size, but it fills only if someone trades against it; whatever is left is cancelled, "
               f"never chased.")


def _iceberg(leg, side, size, allow_pct, limit_price):
    tip = max(1, math.ceil(size / ICEBERG_TIPS))
    return {"kind": "iceberg", "symbol": leg.symbol, "side": side, "size": int(size), "tip": int(tip), "at_s": 0,
            "clip": "iceberg", "window_s": ICEBERG_S, "allow_pct": allow_pct, "limit_price": limit_price,
            "text": f"{side.title()} {int(size)} {leg.symbol} as an iceberg: rests in the book no worse than your limit, "
                    f"shows {int(tip)} at a time, refreshed as it fills, for up to {ICEBERG_S} s"}


def _clips(snap, o, Q, cap_by_leg, allow_pct, lims):
    """The trader's share of each clip, per leg: the same share for every member, clips CLIP_GAP_S apart.
    With rest="iceberg" only the first clip takes liquidity; the rest waits in the book as an iceberg."""
    acts = []
    for i, leg in enumerate(snap.legs):
        share = min(1.0, cap_by_leg[i] / Q) if Q else 1.0
        per_clip = max(1, math.floor(o.size * share)) if share > 0 else 0
        left, k = o.size, 0
        while left > 0 and per_clip > 0 and k < MAX_CLIPS and (k == 0 or o.rest == "slice"):
            q = min(per_clip, left)
            acts.append(_order(leg, o.side, q, k * CLIP_GAP_S, allow_pct[i], lims[i], clip=k + 1))
            left -= q
            k += 1
        if left > 0 and per_clip > 0 and o.rest == "iceberg":
            acts.append(_iceberg(leg, o.side, left, allow_pct[i], lims[i]))
            left = 0
        if left > 0:
            acts.append({"kind": "cancel", "symbol": leg.symbol, "size": int(left), "at_s": 99,
                         "text": f"{int(left)} {leg.symbol} not sent: over capacity inside your limit"})
    return sorted(acts, key=lambda a: (a.get("at_s", 99), a["kind"] == "iceberg", a.get("symbol", "")))


def _leg_view(leg, limit_price, allow_pct):
    m = leg_mid(leg)
    return {"symbol": leg.symbol, "cp": leg.cp, "strike": leg.strike, "mid": m, "mark": leg.mark, "delta": leg.delta,
            "iv": leg.iv, "bid": leg.bids[0][0] if leg.bids else None, "ask": leg.asks[0][0] if leg.asks else None,
            "bid_size": leg.bids[0][1] if leg.bids else None, "ask_size": leg.asks[0][1] if leg.asks else None,
            "contract_value": leg.contract_value, "product_id": leg.product_id, "limit_price": limit_price,
            "allow_pct": allow_pct, "bids": leg.bids[:12], "asks": leg.asks[:12]}


def _detected(snap, state, feed, live_herds, fire_at, now):
    s = feed.summary() if feed else {}
    return {"fire_at": fire_at.isoformat(), "seconds_to_fire": max(0.0, (fire_at - now).total_seconds()),
            "live_herds_on_legs": live_herds, "trades_last10": s.get("last10"), "typical10": s.get("typical10"),
            "tops_watched": s.get("tops_watched"), "tops_with_herd": s.get("tops_with_herd"),
            "feed_mode": s.get("mode"), "spread_pct": state and state["spread"], "depth1": state and state["depth1"],
            "top1": state and state["top"][1], "premium": state and state["premium"]}


def _value(o, snap, state, point, cap, Q, L, curve, decision, fees):
    """Numbers for Delta: the crowd's money, the cost of the herd, what Guardian keeps, Delta's fees, capacity."""
    if not state:
        return {}
    cv = snap.legs[0].contract_value
    prem_usd = state["premium"] * cv                                   # one contract of each leg, in USD
    # Delta's option fee per contract: taker rate x notional, capped at a share of the premium (product API rates)
    fee_usd = sum(min(rate * snap.spot * leg.contract_value, cap_rate * leg_mid(leg) * leg.contract_value)
                  for leg, (rate, cap_rate) in zip(snap.legs, fees))
    pts = [p for p in curve["points"] if not p["over"]] if curve else []
    herd = point["p50"] if point and not point["over"] else None
    clip_cost = None
    if cap and pts:
        clip_cost = min(pts, key=lambda p: abs(math.log(max(p["q"], 1)) - math.log(min(cap, Q))))["p50"]
    if decision == "BLOCK":
        sent = 0.0
    elif decision == "PLACE":
        sent = 1.0
    else:
        sent = min(1.0, cap * (MAX_CLIPS if o.rest == "slice" else 1) / Q)
    base = curve["base"] if curve else 0.0
    h_cost = None if herd is None else herd * prem_usd * Q                      # paid vs fair price, spread included
    h_extra = None if herd is None else max(0.0, herd - base) * prem_usd * Q     # the herd's part: over trading alone
    if decision == "PLACE":
        g_cost = h_cost
    elif decision in ("RESIZE", "HEDGE") and clip_cost is not None:
        g_cost = clip_cost * prem_usd * Q * sent
    else:
        g_cost = None
    saved = None
    if h_cost is not None and g_cost is not None and decision in ("RESIZE", "HEDGE"):
        saved = max(0.0, herd * prem_usd * Q * sent - g_cost)  # same contracts, at the clip's price instead of the herd's
    at_capacity = min(Q, cap * MAX_CLIPS) if cap else 0
    return {"premium_per_contract_usd": prem_usd, "crowd_premium_usd": prem_usd * Q, "herd_cost_usd": h_cost,
            "herd_extra_usd": h_extra, "first_copy": base,
            "guardian_cost_usd": g_cost, "saved_usd": saved, "sent_share": sent,
            "avoided_usd": h_extra if decision == "BLOCK" else None,
            "fee_per_contract_usd": fee_usd, "fees_usd": fee_usd * Q * sent, "fees_at_capacity_usd": fee_usd * at_capacity,
            "capacity": cap, "capacity_copies": int(cap / max(o.copy_size, 1)) if cap else 0, "copies": o.copies,
            "copy_size": o.copy_size, "notional_usd": Q * snap.spot * cv, "limit": L}
