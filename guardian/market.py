"""Live market state from Delta India: option and perp tickers, the legs of an order, their books and fees.

A strangle is the put nearest spot x (1 - width) and the call nearest spot x (1 + width); a straddle is the call and
put at the strike nearest spot. Daily options expire at 12:00 UTC, the same legs the herd study and the impact model
use (herd/analyze.py, proto/extract.py).
"""
import asyncio
import statistics
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

PERP = {"BTC": "BTCUSD", "ETH": "ETHUSD"}
MIN_HOURS_LEFT = 12.0  # default expiry: the next daily one with at least this long to go


def daily_expiries(now, n=3):
    e = now.replace(hour=12, minute=0, second=0, microsecond=0)
    if now >= e:
        e += timedelta(days=1)
    return [e + timedelta(days=i) for i in range(n)]


@dataclass
class Leg:
    symbol: str
    cp: str                 # "C" or "P"
    strike: float
    product_id: int
    mark: float
    delta: float            # per contract of underlying exposure, from Delta's greeks
    iv: float | None
    best_bid: float | None
    best_ask: float | None
    contract_value: float
    tick: float
    bids: list = field(default_factory=list)
    asks: list = field(default_factory=list)


@dataclass
class Snapshot:
    u: str
    structure: str
    expiry: datetime
    spot: float
    legs: list
    perp_symbol: str
    perp_product_id: int
    perp_mid: float
    perp_contract_value: float
    perp_bids: list
    perp_asks: list
    taken_at: float


class Market:
    def __init__(self, prod):
        self.prod = prod
        self._tickers, self._tickers_at = {}, 0.0
        self._perps, self._perps_at = {}, 0.0
        self._products = {}
        self._lock = asyncio.Lock()

    async def option_tickers(self, max_age=5.0):
        async with self._lock:
            if time.time() - self._tickers_at > max_age:
                rows = await self.prod.tickers("call_options,put_options")
                self._tickers = {t["symbol"]: t for t in rows}
                self._tickers_at = time.time()
        return self._tickers

    async def perp_tickers(self, max_age=3.0):
        if time.time() - self._perps_at > max_age:
            rows = await self.prod.tickers("perpetual_futures")
            self._perps = {t["symbol"]: t for t in rows if t["symbol"] in PERP.values()}
            self._perps_at = time.time()
        return self._perps

    async def product(self, symbol):
        if symbol not in self._products:
            self._products[symbol] = await self.prod.product(symbol)
        return self._products[symbol]

    async def expiries(self, u):
        """Daily expiries that are listed for this underlying, with hours left."""
        tick = await self.option_tickers()
        now = datetime.now(timezone.utc)
        listed = {s.split("-")[3] for s in tick if s.split("-")[1] == u}
        return [{"code": e.strftime("%d%m%y"), "utc": e.isoformat(), "hours_left": round((e - now).total_seconds() / 3600, 2)}
                for e in daily_expiries(now) if e.strftime("%d%m%y") in listed]

    async def pick_legs(self, u, structure, width_pct=2.5, expiry=None):
        tick = await self.option_tickers()
        now = datetime.now(timezone.utc)
        exps = await self.expiries(u)
        if not exps:
            raise ValueError(f"no daily {u} options listed")
        if expiry is None:
            # The next daily expiry with at least 12 hours left. Closer to expiry these options are nearly worthless,
            # so the bid-ask spread alone is 10-20% of the premium and every order would be blocked on the spread.
            expiry = next((e["code"] for e in exps if e["hours_left"] >= MIN_HOURS_LEFT), exps[-1]["code"])
        rows = {s: t for s, t in tick.items() if s.split("-")[1] == u and s.endswith("-" + expiry)}
        if not rows:
            raise ValueError(f"no {u} options for expiry {expiry}")
        spot = statistics.median(float(t["spot_price"]) for t in rows.values() if t.get("spot_price"))
        strikes = lambda cp: sorted(float(t["strike_price"]) for s, t in rows.items() if s[0] == cp)  # noqa: E731
        if structure == "strangle":
            w = width_pct / 100
            kp = min(strikes("P"), key=lambda k: abs(k - spot * (1 - w)))
            kc = min(strikes("C"), key=lambda k: abs(k - spot * (1 + w)))
            picks = [("P", kp), ("C", kc)]
        elif structure == "straddle":
            ka = min(set(strikes("P")) & set(strikes("C")), key=lambda k: abs(k - spot))
            picks = [("C", ka), ("P", ka)]
        else:
            raise ValueError(f"unknown structure {structure}")
        legs = []
        for cp, k in picks:
            sym = f"{cp}-{u}-{k:g}-{expiry}"
            t = rows[sym]
            q, g = t.get("quotes") or {}, t.get("greeks") or {}
            legs.append(Leg(symbol=sym, cp=cp, strike=k, product_id=int(t["product_id"]), mark=float(t["mark_price"]),
                            delta=float(g.get("delta") or 0.0), iv=_f(q.get("mark_iv")), best_bid=_f(q.get("best_bid")),
                            best_ask=_f(q.get("best_ask")), contract_value=float(t["contract_value"]),
                            tick=float(t.get("tick_size") or 0.1)))
        exp_dt = datetime.strptime(expiry + "12", "%d%m%y%H").replace(tzinfo=timezone.utc)
        return legs, spot, exp_dt

    async def snapshot(self, u, structure, width_pct=2.5, expiry=None):
        legs, spot, exp_dt = await self.pick_legs(u, structure, width_pct, expiry)
        perp_sym = PERP[u]
        books = await asyncio.gather(*[self.prod.book(leg.symbol) for leg in legs], self.prod.book(perp_sym),
                                     self.perp_tickers())
        for leg, (b, a) in zip(legs, books[:-2]):
            leg.bids, leg.asks = b, a
        pb, pa = books[-2]
        pt = books[-1][perp_sym]
        perp_mid = (pb[0][0] + pa[0][0]) / 2 if pb and pa else float(pt["mark_price"])
        return Snapshot(u=u, structure=structure, expiry=exp_dt, spot=spot, legs=legs, perp_symbol=perp_sym,
                        perp_product_id=int(pt["product_id"]), perp_mid=perp_mid,
                        perp_contract_value=float(pt["contract_value"]), perp_bids=pb, perp_asks=pa, taken_at=time.time())

    async def fee(self, symbol):
        """Delta's taker fee for one contract at the current price, in USD (product API rates)."""
        p = await self.product(symbol)
        return float(p.get("taker_commission_rate") or 0), float((p.get("product_specs") or {}).get("premium_commission_rate") or 1)


def _f(x):
    try:
        return None if x in (None, "") else float(x)
    except (TypeError, ValueError):
        return None
