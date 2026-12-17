"""Delta Exchange REST client: public market data from Delta India, signed orders to Delta's testnet only.

Signing follows docs.delta.exchange: signature = HMAC-SHA256(secret, method + timestamp + path + query + body), sent
with the headers api-key, timestamp and signature. Delta rejects a timestamp more than 5 s away from its own clock, so
requests are signed with Delta's clock (offset measured from /v2/settings), not the server's.
"""
import asyncio
import hashlib
import hmac
import json
import os
import re
import time
from urllib.parse import quote_plus

import httpx

PROD = "https://api.india.delta.exchange"
PROD_WS = "wss://socket.india.delta.exchange"
TESTNET = "https://cdn-ind.testnet.deltaex.org"
USER_AGENT = "guardian-hackathon-prototype"


class DeltaError(Exception):
    def __init__(self, status, payload):
        self.status, self.payload = status, payload
        err = payload.get("error") if isinstance(payload, dict) else None
        self.code = (err.get("code") if isinstance(err, dict) else err) or f"http_{status}"
        # Trading keys are IP-whitelisted: Delta's error names the caller's IP, which is the one to add to the key
        found = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", json.dumps(payload)) if payload else []
        self.ip = found[0] if found else None
        if self.ip and "whitelist" in str(self.code):
            self.code = f"{self.code}: whitelist {self.ip} on the API key"
        super().__init__(f"Delta API error {status}: {self.code}")


def query_string(params):
    """The exact query string Delta signs: '?k=v&k2=v2' in the given order, or '' without params."""
    if not params:
        return ""
    return "?" + "&".join(f"{k}={quote_plus(str(v))}" for k, v in params.items())


def sign(secret, method, timestamp, path, query="", body=""):
    return hmac.new(secret.encode(), (method + timestamp + path + query + body).encode(), hashlib.sha256).hexdigest()


class Delta:
    """One Delta environment. Without a key it can only read public data."""

    def __init__(self, base, key=None, secret=None, timeout=15.0):
        self.base, self.key, self.secret = base, key, secret
        self.http = httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT})
        self.offset_s, self.offset_at = 0.0, 0.0

    @property
    def can_trade(self):
        return bool(self.key and self.secret)

    async def close(self):
        await self.http.aclose()

    async def _send(self, method, path, params=None, body=None, auth=False, retried=False):
        q = query_string(params)
        data = "" if body is None else json.dumps(body, separators=(",", ":"))
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if auth:
            if not self.can_trade:
                raise DeltaError(401, {"error": {"code": "no_api_key_configured"}})
            if self.base != TESTNET:
                raise RuntimeError("Guardian sends authenticated requests to Delta's testnet only")
            await self.sync_clock()
            signed_at = time.time()
            ts = str(int(signed_at + self.offset_s))
            headers.update({"api-key": self.key, "timestamp": ts, "signature": sign(self.secret, method, ts, path, q, data)})
        try:
            return await self._request(method, path, q, data, headers)
        except DeltaError as e:
            ctx = (e.payload.get("error") or {}).get("context") if isinstance(e.payload, dict) else None
            if auth and not retried and e.code == "expired_signature" and isinstance(ctx, dict) and ctx.get("server_time"):
                # Delta says what time it is: correct the clock from its own answer and sign once more
                self.offset_s = float(ctx["server_time"]) - signed_at
                self.offset_at = time.time()
                return await self._send(method, path, params, body, auth, retried=True)
            raise

    async def _request(self, method, path, q, data, headers):
        r = await self.http.request(method, self.base + path + q, content=data or None, headers=headers)
        try:
            payload = r.json()
        except ValueError:
            payload = {"error": {"code": r.text[:200]}}
        if r.status_code >= 400 or (isinstance(payload, dict) and payload.get("success") is False):
            raise DeltaError(r.status_code, payload)
        return payload.get("result", payload) if isinstance(payload, dict) else payload

    # ------------------------------------------------------------------ public
    async def get(self, path, params=None):
        return await self._send("GET", path, params)

    async def sync_clock(self, force=False):
        """Seconds to add to the local clock to get Delta's clock; refreshed every 10 minutes.
        Public answers can come from a CDN cache, which only ever makes a timestamp older, so the newest of two
        sources is the best estimate. A signed request that still arrives "expired" is corrected from Delta's error."""
        if force or time.time() - self.offset_at > 600:
            t0 = time.time()
            settings, tick = await asyncio.gather(self.get("/v2/settings"), self.get("/v2/tickers/BTCUSD"),
                                                  return_exceptions=True)
            t1 = time.time()
            seen = [int(x) / 1e6 for x in (getattr(settings, "get", lambda k: None)("server_time"),
                                           getattr(tick, "get", lambda k: None)("timestamp")) if x]
            if seen:
                self.offset_s = max(seen) - (t0 + t1) / 2
            self.offset_at = t1
        return self.offset_s

    async def tickers(self, contract_types):
        return await self.get("/v2/tickers", {"contract_types": contract_types})

    async def ticker(self, symbol):
        return await self.get(f"/v2/tickers/{symbol}")

    async def book(self, symbol):
        """Full L2 book: bids high to low, asks low to high, as [(price, size)]."""
        ob = await self.get(f"/v2/l2orderbook/{symbol}")
        side = lambda rows: [(float(r["price"]), float(r["size"])) for r in rows]  # noqa: E731
        return side(ob.get("buy", [])), side(ob.get("sell", []))

    async def product(self, symbol):
        return await self.get(f"/v2/products/{symbol}")

    async def trades(self, symbol):
        return await self.get(f"/v2/trades/{symbol}")

    async def candles(self, symbol, resolution, start, end):
        return await self.get("/v2/history/candles", {"resolution": resolution, "symbol": symbol,
                                                      "start": int(start), "end": int(end)})

    # ------------------------------------------------------------------ authenticated (testnet only)
    async def place_order(self, product_id, size, side, limit_price=None, tif="ioc", reduce_only=False, client_id=None,
                          post_only=False):
        body = {"product_id": int(product_id), "size": int(size), "side": side,
                "order_type": "limit_order" if limit_price is not None else "market_order"}
        if limit_price is not None:
            body["limit_price"] = str(limit_price)
            body["time_in_force"] = tif
        if post_only:
            body["post_only"] = True  # rests in the book or is rejected: never takes liquidity
        if reduce_only:
            body["reduce_only"] = True
        if client_id:
            body["client_order_id"] = client_id[:32]
        return await self._send("POST", "/v2/orders", body=body, auth=True)

    async def edit_order(self, order_id, product_id, size=None, limit_price=None):
        body = {"id": int(order_id), "product_id": int(product_id)}
        if size is not None:
            body["size"] = int(size)
        if limit_price is not None:
            body["limit_price"] = str(limit_price)
        return await self._send("PUT", "/v2/orders", body=body, auth=True)

    async def get_order(self, order_id):
        return await self._send("GET", f"/v2/orders/{int(order_id)}", auth=True)

    async def cancel_order(self, order_id, product_id):
        return await self._send("DELETE", "/v2/orders", body={"id": int(order_id), "product_id": int(product_id)},
                                auth=True)

    async def positions(self):
        return await self._send("GET", "/v2/positions/margined", auth=True)

    async def balances(self):
        return await self._send("GET", "/v2/wallet/balances", auth=True)

    async def open_orders(self):
        return await self._send("GET", "/v2/orders", {"states": "open"}, auth=True)


def testnet_from_env():
    """The team's own Delta testnet (demo account) key, from DELTA_TESTNET_KEY / DELTA_TESTNET_SECRET."""
    return Delta(TESTNET, os.environ.get("DELTA_TESTNET_KEY") or None, os.environ.get("DELTA_TESTNET_SECRET") or None)
