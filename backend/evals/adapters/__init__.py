"""Adapters turn an eval case into one raw agent response.

  stub       a deterministic reference agent in this package (no backend imports, no network)
  inprocess  calls the real request agent inside this Python process (needs the backend's deps)
  http       POSTs to a running backend: /api/agents/request
  auto       inprocess when the real entry point can be found, otherwise stub (and says so)
"""
from __future__ import annotations

from evals.adapters.base import Adapter, AdapterUnavailable


def make(name: str, **opts) -> Adapter:
    if name == "stub":
        from evals.adapters.stub import StubAdapter
        return StubAdapter(**opts)
    if name == "inprocess":
        from evals.adapters.inprocess import InProcessAdapter
        return InProcessAdapter(**opts)
    if name == "http":
        from evals.adapters.http import HttpAdapter
        return HttpAdapter(**opts)
    if name == "auto":
        try:
            from evals.adapters.inprocess import InProcessAdapter
            return InProcessAdapter(**opts)
        except AdapterUnavailable as e:
            from evals.adapters.stub import StubAdapter
            a = StubAdapter(**opts)
            a.note = f"real agent not available ({e}); used the stub reference agent"
            return a
    raise ValueError(f"unknown adapter {name!r}")
