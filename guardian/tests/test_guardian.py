"""Offline tests: request signing, herd bursts, the four decisions, hedge sizing and a simulated run.

  python -m pytest guardian/tests -q        (from the repository root)
"""
import asyncio
import hashlib
import hmac
import time
from datetime import datetime, timedelta, timezone

import pytest

from guardian.delta import TESTNET, Delta, DeltaError, query_string, sign
from guardian.engine import OrderIn, decide, expected_hedge, gap_delta
from guardian.execute import Executor, round_tick
from guardian.feed import Feed
from guardian.market import Leg, Snapshot
from guardian.model import Impact, walk

US = 1_000_000


# ------------------------------------------------------------------ signing
def test_signature_matches_delta_recipe():
    ts, path, q, body = "1700000000", "/v2/orders", query_string({"product_id": 1, "state": "open"}), ""
    assert q == "?product_id=1&state=open"
    want = hmac.new(b"s3cret", ("GET" + ts + path + q + body).encode(), hashlib.sha256).hexdigest()
    assert sign("s3cret", "GET", ts, path, q, body) == want


def test_orders_only_to_testnet():
    d = Delta("https://api.india.delta.exchange", "k", "s")
    with pytest.raises(RuntimeError):
        asyncio.run(d._send("POST", "/v2/orders", body={}, auth=True))
    nokey = Delta(TESTNET)
    with pytest.raises(DeltaError):
        asyncio.run(nokey._send("POST", "/v2/orders", body={}, auth=True))


def test_expired_signature_is_corrected_from_deltas_clock_and_retried_once():
    import httpx
    stamps = []

    def handler(request):
        stamps.append(int(request.headers["timestamp"]))
        if len(stamps) == 1:  # a stale clock: Delta answers with its own time
            return httpx.Response(401, json={"success": False, "error": {"code": "expired_signature", "context": {
                "request_time": stamps[0], "server_time": stamps[0] + 76}}})
        return httpx.Response(200, json={"success": True, "result": {"id": 7, "state": "closed", "size": 1,
                                                                      "unfilled_size": 0}})

    async def go():
        d = Delta(TESTNET, "k", "s")
        d.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        d.offset_s, d.offset_at = -76.0, time.time()
        return await d.place_order(1, 1, "buy", limit_price=1)

    assert asyncio.run(go())["id"] == 7
    assert len(stamps) == 2 and stamps[1] - stamps[0] >= 75


def test_ip_whitelist_error_names_the_ip():
    e = DeltaError(401, {"success": False, "error": {"code": "ip_not_whitelisted_for_api_key",
                                                     "context": {"client_ip": "34.12.56.78"}}})
    assert e.ip == "34.12.56.78" and "whitelist 34.12.56.78" in e.code


# ------------------------------------------------------------------ herd bursts
def make_feed():
    f = Feed(prod=None, market=None)
    f.offset_s = 0.0
    return f


def test_ws_burst_counts_separate_orders():
    f = make_feed()
    t0 = time.time() - 60
    for i in range(6):
        f._trade(t0 + i * 0.25, "C-ETH-1400-171226", 5, "buy", distinct=True)
    f._trade(t0 + 1.5, "C-ETH-1400-171226", 3, "buy", distinct=True)   # same timestamp twice: one sweeping order
    f._trade(t0 + 1.5, "C-ETH-1400-171226", 2, "buy", distinct=True)
    f._trade(t0 + 9, "C-ETH-1400-171226", 1, "sell", distinct=True)    # other side, alone: no burst
    f._close_bursts()
    assert len(f.bursts) == 1
    b = f.bursts[0]
    assert b["orders"] == 7 and b["side"] == "buy" and b["contracts"] == 35


def test_no_burst_from_few_orders_or_one_sweep_over_rest():
    f = make_feed()
    t0 = int(time.time()) - 60
    for i in range(4):
        f._trade(t0 + i * 0.3, "P-BTC-44000-171226", 1, "sell", distinct=True)
    for _ in range(12):  # one big order sweeping the book: 12 fills in the same second, REST times
        f._trade(t0 + 20, "P-BTC-44000-171226", 100, "sell", distinct=False)
    f._close_bursts()
    assert len(f.bursts) == 0
    for i in range(12):  # a real herd over REST: many fills spread over two seconds
        f._trade(t0 + 40 + (i % 2), "P-BTC-44000-171226", 2, "sell", distinct=False)
    f._close_bursts()
    assert len(f.bursts) == 1


def test_websocket_messages_and_late_trades():
    f = make_feed()
    t0 = int((time.time() - 60) * US)
    f._ws_msg({"type": "all_trades_snapshot", "symbol": "P-ETH-1340-171226", "trades": [
        {"timestamp": t0 + i * 200_000, "size": 3, "price": "12.0", "buyer_role": "maker", "seller_role": "taker"}
        for i in range(5)]})
    f._ws_msg({"type": "all_trades", "symbol": "P-ETH-1340-171226", "timestamp": t0 + 1_500_000, "size": 2,
               "price": "11.9", "buyer_role": "maker", "seller_role": "taker"})
    f._ws_msg({"type": "all_trades", "symbol": "P-ETH-1340-171226", "timestamp": t0 + 100_000, "size": 1,
               "price": "12.0", "buyer_role": "maker", "seller_role": "taker"})  # arrives late
    f._ws_msg({"type": "v2/ticker", "symbol": "ETHUSD", "quotes": {"best_bid": "1375.9", "best_ask": "1376.1"}})
    f._close_bursts()
    assert len(f.bursts) == 1
    b = f.bursts[0]
    assert b["side"] == "sell" and b["orders"] == 7 and b["from"] <= b["to"]
    assert f.mids["ETH"] and f.mids["ETH"][-1][1] == 1376.0


# ------------------------------------------------------------------ the decision on synthetic books
def leg(sym, cp, strike, mid, delta, depth, levels=20, step=0.01, spread=0.02):
    bids = [(round(mid * (1 - spread / 2 - i * step), 4), depth) for i in range(levels)]
    asks = [(round(mid * (1 + spread / 2 + i * step), 4), depth) for i in range(levels)]
    return Leg(symbol=sym, cp=cp, strike=strike, product_id=1, mark=mid, delta=delta, iv=0.5, best_bid=bids[0][0],
               best_ask=asks[0][0], contract_value=0.01, tick=0.01, bids=bids, asks=asks)


class FakeMarket:
    def __init__(self, put_depth=10_000, call_depth=10_000, spread=0.02):
        self.put_depth, self.call_depth, self.spread = put_depth, call_depth, spread

    async def snapshot(self, u, structure, width_pct=2.5, expiry=None):
        exp = (datetime.now(timezone.utc) + timedelta(hours=20)).replace(minute=0, second=0, microsecond=0)
        legs = [leg("P-ETH-1340-171226", "P", 1340, 12.0, -0.28, self.put_depth, spread=self.spread),
                leg("C-ETH-1420-171226", "C", 1420, 8.0, 0.23, self.call_depth, spread=self.spread)]
        return Snapshot(u="ETH", structure="strangle", expiry=exp, spot=1376.0, legs=legs, perp_symbol="ETHUSD",
                        perp_product_id=3136, perp_mid=1376.0, perp_contract_value=0.01,
                        perp_bids=[(1375.9, 1e6)], perp_asks=[(1376.1, 1e6)], taken_at=time.time())

    async def fee(self, symbol):
        return 0.0001, 0.035


@pytest.fixture(scope="module")
def impact():
    return Impact()


def run_decide(impact, market, **kw):
    result, snap = asyncio.run(decide(OrderIn(**kw), market, impact, None))
    return result, snap


def test_place_when_the_book_takes_the_crowd(impact):
    r, _ = run_decide(impact, FakeMarket(), copies=10, copy_size=10, max_cost_pct=3)
    assert r["decision"] == "PLACE"
    assert [a["size"] for a in r["actions"] if a["kind"] == "order"] == [100, 100]


def test_resize_shares_capacity_fairly(impact):
    r, _ = run_decide(impact, FakeMarket(), copies=400, copy_size=50, max_cost_pct=3)
    assert r["decision"] == "RESIZE"
    cap, crowd = r["numbers"]["capacity"], r["numbers"]["crowd"]
    first = [a["size"] for a in r["actions"] if a["kind"] == "order" and a["clip"] == 1]
    assert first[0] == first[1] == max(1, int(100 * cap / crowd))
    assert sum(a["size"] for a in r["actions"] if a["kind"] == "order") <= 200


def test_block_when_crowd_needs_more_than_five_clips(impact):
    r, _ = run_decide(impact, FakeMarket(), copies=5000, copy_size=100, max_cost_pct=3)
    assert r["decision"] == "BLOCK"
    assert all(a["kind"] == "block" for a in r["actions"])


def test_block_when_spread_alone_breaks_limit(impact):
    r, _ = run_decide(impact, FakeMarket(spread=0.06), copies=0, max_cost_pct=1)
    assert r["decision"] == "BLOCK" and "spread" in r["headline"]


def test_hedge_when_one_leg_is_thin(impact):
    r, snap = run_decide(impact, FakeMarket(call_depth=600), copies=400, copy_size=50, max_cost_pct=3, legs="hedge")
    assert r["decision"] == "HEDGE"
    put = sum(a["size"] for a in r["actions"] if a["kind"] == "order" and a["symbol"].startswith("P"))
    call = sum(a["size"] for a in r["actions"] if a["kind"] == "order" and a["symbol"].startswith("C"))
    assert put > call
    # selling more puts than calls leaves long delta: the hedge sells the perpetual
    assert r["numbers"]["expected_hedge"] < 0
    same, _ = run_decide(impact, FakeMarket(call_depth=600), copies=400, copy_size=50, max_cost_pct=3, legs="equal")
    assert same["decision"] in ("RESIZE", "BLOCK")


def test_gap_delta_and_hedge_size():
    m = FakeMarket()
    snap = asyncio.run(m.snapshot("ETH", "strangle"))
    # sold 100 puts (delta -0.28) and 60 calls: 40 unmatched short puts = +40 x 0.28 x 0.01 ETH of delta
    assert gap_delta(snap.legs, "sell", [100, 60]) == pytest.approx(0.112)
    assert expected_hedge(snap, "sell", [100, 60]) == -11
    assert expected_hedge(snap, "sell", [80, 80]) == 0


def test_walk_and_ticks():
    assert walk([(10, 5), (9, 5)], 10) == pytest.approx(9.5)
    assert walk([(10, 5)], 6) is None
    assert round_tick(12.345, 0.05, up=True) == pytest.approx(12.35)
    assert round_tick(12.345, 0.05, up=False) == pytest.approx(12.30)


# ------------------------------------------------------------------ a simulated run, end to end
class FakeProd:
    def __init__(self, market):
        self.market = market

    async def book(self, symbol):
        snap = await self.market.snapshot("ETH", "strangle")
        if symbol == "ETHUSD":
            return snap.perp_bids, snap.perp_asks
        lg = next(x for x in snap.legs if x.symbol == symbol)
        return lg.bids, lg.asks


def test_simulated_run_fills_and_hedges(impact):
    m = FakeMarket(call_depth=600)

    async def go():
        result, snap = await decide(OrderIn(copies=400, copy_size=50, max_cost_pct=3, legs="hedge"), m, impact, None)
        ex = Executor(FakeProd(m), Delta(TESTNET), m, time_scale=0)  # no waiting between clips in the test
        run = ex.start(result, snap)
        for _ in range(200):
            await asyncio.sleep(0.02)
            if run.state != "running":
                break
        return run

    run = asyncio.run(go())
    assert run.state == "done", run.error
    assert run.mode == "simulated"
    filled = [v["filled"] for v in run.fills.values()]
    assert filled[0] != filled[1]
    assert run.hedge and run.hedge["side"] == "sell"
    assert any("Hedge" in e["text"] for e in run.events)


# ------------------------------------------------------------------ the iceberg
def test_resize_can_rest_the_rest_as_an_iceberg(impact):
    r, _ = run_decide(impact, FakeMarket(), copies=400, copy_size=50, max_cost_pct=3, rest="iceberg")
    assert r["decision"] == "RESIZE" and "iceberg" in r["headline"]
    now = {a["symbol"]: a["size"] for a in r["actions"] if a["kind"] == "order"}
    ice = [a for a in r["actions"] if a["kind"] == "iceberg"]
    assert len(ice) == 2 and all(a["clip"] == 1 for a in r["actions"] if a["kind"] == "order")
    for a in ice:
        assert a["size"] == 100 - now[a["symbol"]]                 # the rest of the trader's order, nothing more
        assert a["tip"] == -(-a["size"] // 5) and a["window_s"] == 20


def test_passive_price_never_crosses_and_respects_the_limit():
    from guardian.execute import passive_price
    bids, asks = [(10.00, 5)], [(10.50, 5)]
    assert passive_price("sell", bids, asks, 9.80, 0.05) == (pytest.approx(10.45), True)    # one tick better: first in line
    assert passive_price("sell", bids, [(10.05, 5)], 9.80, 0.05) == (pytest.approx(10.05), False)  # 1-tick spread: join
    assert passive_price("sell", bids, asks, 10.60, 0.05) == (pytest.approx(10.60), False)  # never below the limit
    assert passive_price("buy", bids, asks, 10.80, 0.05) == (pytest.approx(10.05), True)
    assert passive_price("buy", bids, asks, 9.90, 0.05) == (pytest.approx(9.90), False)     # never above the limit


class TradesProd(FakeProd):
    """Delta India's public tape, as the simulation reads it: real trades after the tip was posted."""
    offset_s = 0.0

    def __init__(self, market, rows):
        super().__init__(market)
        self.rows = rows

    async def trades(self, symbol):
        return self.rows


def test_simulated_iceberg_fills_only_from_real_trades_at_or_through_its_price():
    m = FakeMarket()
    later, earlier = int((time.time() + 5) * US), int((time.time() - 60) * US)
    rows = [{"timestamp": later, "price": "12.11", "size": "7", "buyer_role": "taker"},     # hits our ask: counts
            {"timestamp": later, "price": "12.20", "size": "50", "seller_role": "taker"},   # wrong side
            {"timestamp": later, "price": "12.00", "size": "50", "buyer_role": "taker"},    # below our price
            {"timestamp": earlier, "price": "12.50", "size": "50", "buyer_role": "taker"}]  # before we posted
    ex = Executor(TradesProd(m, rows), Delta(TESTNET), m, time_scale=0.01)
    run = type("R", (), {"id": "t", "calls": [], "error": None, "log": lambda *a, **k: None})()
    f = {"asked": 0, "filled": 0, "cost": 0.0, "mid_sum": 0.0, "orders": []}
    a = {"size": 30, "tip": 10, "window_s": 20, "allow_pct": 0.03}
    venue = {"symbol": "P-ETH-1340-171226", "product_id": 1, "tick": 0.01}
    asyncio.run(ex._iceberg_leg(run, a, venue, f, "sell"))
    assert f["filled"] == 7 and f["rested"] == 30 and f["rested_filled"] == 7
    assert f["orders"][0]["limit"] == pytest.approx(12.11)       # one tick inside the 11.88 / 12.12 market
    assert run.calls[0]["body"]["post_only"] is True and run.calls[0]["host"] == "simulation, not sent"


class FakeTestnet:
    """A testnet account: the first tip fills while resting, the second fills 3 of 10, then the window ends."""
    can_trade = True

    def __init__(self, market):
        self.market, self.placed, self.cancelled, self.n = market, [], [], 0

    async def book(self, symbol):
        return await FakeProd(self.market).book(symbol)

    async def place_order(self, product_id, size, side, **kw):
        self.n += 1
        self.placed.append(kw | {"size": size, "side": side})
        return {"id": self.n, "state": "open", "size": size, "unfilled_size": size}

    async def get_order(self, oid):
        if oid == 1:
            return {"id": 1, "state": "closed", "size": 10, "unfilled_size": 0, "average_fill_price": "12.11"}
        return {"id": oid, "state": "open", "size": 10, "unfilled_size": 7, "average_fill_price": "12.11"}

    async def cancel_order(self, oid, product_id):
        self.cancelled.append(oid)
        return {"id": oid, "state": "cancelled", "size": 10, "unfilled_size": 7, "average_fill_price": "12.11"}


def test_testnet_iceberg_rests_post_only_tips_and_cancels_the_rest():
    m = FakeMarket()
    tn = FakeTestnet(m)
    ex = Executor(FakeProd(m), tn, m, time_scale=0.01)
    run = type("R", (), {"id": "t", "calls": [], "error": None, "log": lambda *a, **k: None})()
    f = {"asked": 0, "filled": 0, "cost": 0.0, "mid_sum": 0.0, "orders": []}
    a = {"size": 30, "tip": 10, "window_s": 20, "allow_pct": 0.03}
    asyncio.run(ex._iceberg_leg(run, a, {"symbol": "P-ETH-1340-171226", "product_id": 1, "tick": 0.01}, f, "sell"))
    assert all(p["post_only"] is True and p["tif"] == "gtc" for p in tn.placed)
    assert len(tn.placed) == 2 and tn.cancelled == [2]               # the second tip didn't fill in time
    assert f["filled"] == 13 and f["rested_filled"] == 13
