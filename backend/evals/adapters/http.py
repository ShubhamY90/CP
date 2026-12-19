"""POST each request to a running backend.

  EVAL_API_URL    default http://localhost:8000
  EVAL_API_PATH   default /api/agents/request
  EVAL_API_TOKEN  a Firebase ID token for an insurer/admin user (sent as Bearer)
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from evals.adapters.base import Adapter, AdapterUnavailable


class HttpAdapter(Adapter):
    name = "http"

    def __init__(self, url: str | None = None, token: str | None = None, timeout: float = 120.0, **opts: Any) -> None:
        super().__init__(**opts)
        self.url = (url or os.environ.get("EVAL_API_URL", "http://localhost:8000")).rstrip("/") + \
            os.environ.get("EVAL_API_PATH", "/api/agents/request")
        self.token = token or os.environ.get("EVAL_API_TOKEN", "")
        self.timeout = timeout
        if not self.token:
            raise AdapterUnavailable("EVAL_API_TOKEN is not set (the endpoint needs an insurer/admin token)")
        self.note = f"POST {self.url}"

    def run(self, case: dict) -> dict:
        req = urllib.request.Request(self.url, data=json.dumps({"text": case["request"]}).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from None
