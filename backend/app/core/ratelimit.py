"""In-process rate limiting for the expensive agent routes.

Each agent run can call the LLM several times and fan out to weather, retrieval and Firestore, so the
routes that start one are limited per caller and per client IP (sliding window, in memory):

    AGENT_RATE_LIMIT     "10/minute"  per signed-in caller (keyed by a hash of their bearer token)
    AGENT_IP_RATE_LIMIT  "30/minute"  per client IP, so rotating tokens does not get around the limit

Limits are per worker process: with N uvicorn workers the effective ceiling is N times higher.
That is fine for one small instance; move the counters to Redis before scaling out.
Over the limit the API answers 429 with a Retry-After header.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections import deque

from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger(__name__)

LIMITED = {("POST", "/api/agents/request"), ("POST", "/api/agents/run"), ("POST", "/api/agents/ask")}
_UNITS = {"second": 1, "sec": 1, "s": 1, "minute": 60, "min": 60, "m": 60, "hour": 3600, "h": 3600}


def parse_limit(spec: str) -> tuple[int, float]:
    """'10/minute' -> (10, 60.0). '0/...' or 'off' turns the limit off."""
    spec = (spec or "").strip().lower()
    if spec in ("", "off", "none"):
        return 0, 60.0
    count, _, unit = spec.partition("/")
    return int(count), float(_UNITS.get(unit.strip() or "minute", 60))


class SlidingWindow:
    def __init__(self, limit: int, window_s: float) -> None:
        self.limit, self.window = limit, window_s
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._last_sweep = time.monotonic()

    def hit(self, key: str) -> float:
        """Record a hit. Returns 0 when allowed, else the seconds until the next slot frees."""
        if self.limit <= 0:
            return 0.0
        now = time.monotonic()
        with self._lock:
            if now - self._last_sweep > self.window:          # forget idle callers
                self._hits = {k: q for k, q in self._hits.items() if q and now - q[-1] < self.window}
                self._last_sweep = now
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= self.limit:
                return max(self.window - (now - q[0]), 0.001)
            q.append(now)
            return 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


user_limiter = SlidingWindow(*parse_limit(os.getenv("AGENT_RATE_LIMIT", "10/minute")))
ip_limiter = SlidingWindow(*parse_limit(os.getenv("AGENT_IP_RATE_LIMIT", "30/minute")))


class AgentRateLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (scope.get("method"), scope.get("path", "").rstrip("/")) not in LIMITED:
            await self.app(scope, receive, send)
            return

        ip = (scope.get("client") or ("unknown", 0))[0]
        auth = ""
        for k, v in scope.get("headers") or []:
            if k == b"authorization":
                auth = v.decode("latin-1")
                break
        caller = hashlib.sha256(auth.encode()).hexdigest()[:16] if auth else f"anon:{ip}"

        wait = ip_limiter.hit(ip) or user_limiter.hit(caller)
        if not wait:
            await self.app(scope, receive, send)
            return

        retry = max(1, int(wait + 0.999))
        log.warning("rate limit hit", extra={"path": scope.get("path"), "client_ip": ip, "retry_after_s": retry})
        body = json.dumps({"detail": f"Too many agent requests. Try again in {retry}s."}).encode()
        await send({"type": "http.response.start", "status": 429, "headers": [
            (b"content-type", b"application/json"),
            (b"retry-after", str(retry).encode()),
            (b"content-length", str(len(body)).encode()),
        ]})
        await send({"type": "http.response.body", "body": body})
