"""Guardian web app: FastAPI backend and a one-page front end.

  uvicorn guardian.app:app --port 8000        (from the repository root)

Live market data comes from Delta India's public API. Orders go to Delta's testnet with the team's own key, read
from the environment variables DELTA_TESTNET_KEY and DELTA_TESTNET_SECRET. Without them the app still runs every
decision on live data and simulates the orders on the live book, labelled as a simulation on screen.
"""
import json
import math
import os
import time
from contextlib import asynccontextmanager
from dataclasses import fields
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .delta import PROD, Delta, DeltaError, testnet_from_env
from .engine import OrderIn, decide
from .execute import Executor
from .feed import Feed
from .market import Market
from .model import MODEL_DIR, Impact, next_top_of_hour

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
S = {}


@asynccontextmanager
async def lifespan(app):
    prod, testnet = Delta(PROD), testnet_from_env()
    market = Market(prod)
    S.update(prod=prod, testnet=testnet, market=market, impact=Impact(),
             feed=Feed(prod, market, prefer_ws=os.environ.get("GUARDIAN_FEED", "ws") != "rest"),
             executor=Executor(prod, testnet, market), last_exec=0.0, testnet_check={"at": 0, "ok": None, "error": None})
    S["feed"].start()
    yield
    S["feed"].task.cancel()
    await prod.close()
    await testnet.close()


app = FastAPI(title="Guardian", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def clean(x):
    """JSON-safe: NaN and infinity become null."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if hasattr(x, "item"):  # numpy scalars
        return clean(x.item())
    return x


def ok(x):
    return JSONResponse(clean(x))


async def order_from(request: Request):
    try:
        body = await request.json()
    except ValueError:
        body = {}
    names = {f.name for f in fields(OrderIn)}
    return OrderIn(**{k: v for k, v in (body or {}).items() if k in names})


@app.get("/")
async def index():
    return FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-cache"})


@app.get("/api/status")
async def status():
    t, chk = S["testnet"], S["testnet_check"]
    if t.can_trade and time.time() - chk["at"] > 60:
        try:
            await t.balances()
            chk.update(at=time.time(), ok=True, error=None)
        except Exception as e:
            chk.update(at=time.time(), ok=False, error=str(getattr(e, "code", e)))
    f = S["feed"]
    return ok({"mode": S["executor"].mode, "testnet_key": t.can_trade, "testnet_ok": chk["ok"],
               "testnet_error": chk["error"], "feed": f.status, "feed_mode": f.mode, "exchange_time": f.now(),
               "model_dir": os.path.relpath(MODEL_DIR, os.path.join(HERE, "..")), "model_check": S["impact"].metrics})


@app.get("/api/live")
async def live():
    return ok(S["feed"].summary())


@app.get("/api/expiries")
async def expiries(u: str = "ETH"):
    return ok(await S["market"].expiries("BTC" if u == "BTC" else "ETH"))


@app.post("/api/check")
async def check(request: Request):
    o = await order_from(request)
    try:
        result, _ = await decide(o, S["market"], S["impact"], S["feed"])
    except (DeltaError, ValueError, KeyError) as e:
        raise HTTPException(502, f"Delta data unavailable: {e}")
    return ok(result)


@app.post("/api/execute")
async def execute(request: Request):
    ex = S["executor"]
    if ex.busy() or time.time() - S["last_exec"] < 2.0:
        raise HTTPException(429, "Guardian is already sending orders; try again in a few seconds")
    S["last_exec"] = time.time()
    o = await order_from(request)
    try:
        result, snap = await decide(o, S["market"], S["impact"], S["feed"])  # decide again on the freshest books
    except (DeltaError, ValueError, KeyError) as e:
        raise HTTPException(502, f"Delta data unavailable: {e}")
    run = ex.start(result, snap)
    return ok({"run": run.view(), "result": result})


@app.post("/api/arm")
async def arm(request: Request):
    """Arm the order for the next top of the hour: Guardian decides on the books of that moment and acts."""
    ex, feed = S["executor"], S["feed"]
    if ex.armed():
        raise HTTPException(429, "An order is already armed for the next top of the hour")
    o = await order_from(request)
    o.timing = "herd"
    fire_at = next_top_of_hour(datetime.fromtimestamp(feed.now(), timezone.utc))
    run = ex.arm(fire_at, feed.now, lambda: decide(OrderIn(**{f.name: getattr(o, f.name) for f in fields(OrderIn)}),
                                                   S["market"], S["impact"], S["feed"]))
    return ok({"run": run.view()})


@app.get("/api/run/{run_id}")
async def run_view(run_id: str):
    run = S["executor"].runs.get(run_id)
    if not run:
        raise HTTPException(404, "no such run")
    return ok(run.view())


@app.get("/api/journal")
async def journal():
    return ok(S["executor"].journal)


@app.get("/api/account")
async def account():
    try:
        return ok(await S["executor"].account())
    except Exception as e:
        return ok({"mode": S["executor"].mode, "error": str(getattr(e, "code", e)), "positions": [], "balances": []})


@app.post("/api/close_all")
async def close_all():
    return ok(await S["executor"].close_all())


@app.get("/api/evidence")
async def evidence():
    """What the recorded data showed (proto/out), for the 'why we believe this' panel."""
    out = {}
    for name in ("real_herds", "impact_metrics", "router"):
        p = os.path.join(MODEL_DIR, f"{name}.json")
        if os.path.exists(p):
            out[name] = json.load(open(p, encoding="utf-8"))
    rh = out.get("real_herds", {})
    router = out.get("router", {})
    return ok({"real_herds": {k: rh.get(k) for k in ("definition", "tops_of_hour", "share_of_tops_of_hour_with_a_burst",
                                                     "share_of_control_minutes_with_a_burst", "bursts_per_top_of_hour",
                                                     "two_leg_herds_per_top_of_hour", "two_leg_herds_per_control_minute")}
                              | {"biggest_two_leg": (rh.get("biggest_two_leg") or [None])[0]},
               "impact": out.get("impact_metrics"),
               "router": [r for r in router.get("table", []) if r["q"] == 5000 or r["q"] == 20000]})
