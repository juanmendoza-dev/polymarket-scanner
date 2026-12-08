import asyncio
import json
import logging
import time
from typing import Any
from urllib.parse import urlparse

import httpx

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"

log = logging.getLogger(__name__)

RETRYABLE = {429, 500, 502, 503, 504}


class ClobForbidden(Exception):
    pass


class RequestFailed(Exception):
    def __init__(self, message: str, status: int | None = None, body: str | None = None):
        super().__init__(message if body is None else f"{message}: {body}")
        self.status = status
        self.body = body


class _Bucket:
    def __init__(self, rps: float):
        self.interval = 1.0 / rps
        self.next_allowed = 0.0
        self.lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self.lock:
            now = time.monotonic()
            wait = self.next_allowed - now
            self.next_allowed = max(now, self.next_allowed) + self.interval
        if wait > 0:
            await asyncio.sleep(wait)


class Http:
    def __init__(self, cfg_http: dict, transport: httpx.AsyncBaseTransport | None = None):
        self.retries = cfg_http["retries"]
        self.backoff = cfg_http["backoff_base_s"]
        self.sem = asyncio.Semaphore(cfg_http["max_concurrency"])
        self.buckets = {
            urlparse(GAMMA).netloc: _Bucket(cfg_http["gamma_rps_cap"]),
            urlparse(CLOB).netloc: _Bucket(cfg_http["clob_rps_cap"]),
        }
        if "openmeteo_rps_cap" in cfg_http:  # one quota across Open-Meteo hosts
            meteo = _Bucket(cfg_http["openmeteo_rps_cap"])
            self.buckets["single-runs-api.open-meteo.com"] = meteo
            self.buckets["api.open-meteo.com"] = meteo
        if "aviationweather_rps_cap" in cfg_http:
            self.buckets["aviationweather.gov"] = _Bucket(cfg_http["aviationweather_rps_cap"])
        self.client = httpx.AsyncClient(
            headers={"User-Agent": cfg_http["user_agent"]},
            timeout=30.0,
            transport=transport,
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.aclose()

    async def aclose(self) -> None:
        await self.client.aclose()

    async def get_json(self, url: str, params: dict | None = None) -> Any:
        return await self._request("GET", url, params=params)

    async def post_json(self, url: str, body: Any) -> Any:
        return await self._request("POST", url, json=body)

    async def _request(self, method: str, url: str, **kwargs) -> Any:
        host = urlparse(url).netloc
        bucket = self.buckets.get(host)
        last_error = ""
        status = None
        for attempt in range(self.retries + 1):
            if attempt:
                await asyncio.sleep(self.backoff * 2 ** (attempt - 1))
            if bucket:
                await bucket.acquire()
            try:
                async with self.sem:
                    resp = await self.client.request(method, url, **kwargs)
            except httpx.TransportError as e:  # timeouts, resets, dropped connections
                last_error, status = f"{type(e).__name__}: {e}", None
                continue
            status = resp.status_code
            body = resp.content[:300].decode("utf-8", "replace")
            if status == 200:
                try:
                    return json.loads(resp.content.decode("utf-8"))
                except ValueError:  # e.g. a Cloudflare HTML page with a 200
                    last_error = "non-JSON 200 body"
                    continue
            if status == 403 and host == urlparse(CLOB).netloc:
                raise ClobForbidden(
                    f"403 from {url}: CLOB rejected the request, almost always a missing/blocked "
                    "User-Agent. Check [http].user_agent in config.toml."
                )
            if status not in RETRYABLE:
                raise RequestFailed(f"{method} {url} -> HTTP {status}", status, body)
            last_error = f"HTTP {status}"
            log.warning("%s %s -> %s, retry %d/%d", method, url, last_error, attempt + 1, self.retries)
        raise RequestFailed(
            f"{method} {url} failed after {self.retries} retries: {last_error}", status, body if status else None
        )
