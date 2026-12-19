"""Call the real request agent in this process.

The entry point is found in this order:
  1. --entry / EVAL_ENTRYPOINT, as "package.module:function"
  2. the first of CANDIDATES that imports

The function is called as fn(text, **kwargs), passing only the keyword arguments its signature accepts
from: narrate, farms, get_policy, paid_for_policy, claim_exists, llm, offline. In offline mode the LLM
client is patched to return None, so the agent uses its deterministic fallbacks (no key, no network).
Its return value may be a dict or a pydantic model.
"""
from __future__ import annotations

import importlib
import inspect
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable

from evals.adapters.base import Adapter, AdapterUnavailable

BACKEND = Path(__file__).resolve().parents[2]
CANDIDATES = (
    "app.services.agents.request:run_request",
    "app.services.agents.graph:run_request",
    "app.services.agents:run_request",
    "app.services.agents.intake:run_request",
    "app.services.agents.intake:handle_request",
    "app.services.agents.pipeline:run_request",
)


def _load(spec: str) -> Callable:
    mod, _, fn = spec.partition(":")
    return getattr(importlib.import_module(mod), fn)


class InProcessAdapter(Adapter):
    name = "inprocess"

    def __init__(self, entry: str | None = None, offline: bool = True, **opts: Any) -> None:
        super().__init__(**opts)
        if str(BACKEND) not in sys.path:
            sys.path.insert(0, str(BACKEND))
        self.offline = offline
        tried = []
        specs = [entry or os.environ.get("EVAL_ENTRYPOINT")] if (entry or os.environ.get("EVAL_ENTRYPOINT")) else list(CANDIDATES)
        self.fn = None
        for spec in specs:
            try:
                self.fn, self.entry = _load(spec), spec
                break
            except (ImportError, AttributeError) as e:
                tried.append(f"{spec} ({type(e).__name__}: {e})")
        if self.fn is None:
            missing = {m.group(1) for t in tried for m in [re.search(r"No module named '([^'.]+)", t)] if m}
            if missing and not missing & {"app"} and all("ModuleNotFoundError" in t for t in tried):
                raise AdapterUnavailable(f"backend dependency not installed: {', '.join(sorted(missing))}")
            raise AdapterUnavailable("no request-agent entry point found; tried " + "; ".join(tried))
        self.params = set(inspect.signature(self.fn).parameters)
        self.kwargs = self._fixtures()
        if offline:
            self._patch_llm()
        self.note = f"entry {self.entry}" + (" (offline: LLM patched out)" if offline else " (live LLM)")

    def describe(self) -> dict:
        return {"name": self.name, "note": self.note, "entry": self.entry, "offline": self.offline}

    def _fixtures(self) -> dict:
        """Offline injections, each passed only if the entry point accepts it:
        narrate/chat return None (deterministic text), weather skips the live Open-Meteo call, farms and
        policies come from the backend's test helpers, and get_claim serves claims built with the real
        claim engine for the ids the eval cases ask about."""
        kw: dict[str, Any] = {}
        if self.offline:
            if "narrate" in self.params:
                kw["narrate"] = lambda role, facts: None
            if "chat" in self.params:
                kw["chat"] = lambda system, user: None
            if "weather" in self.params:
                try:
                    from app.services.tools import weather as weather_mod
                    kw["weather"] = lambda *a, **k: [s for s in weather_mod.chain(*a, **k) if s[0] != "open_meteo"]
                except Exception:  # noqa: BLE001
                    pass
        if "offline" in self.params:
            kw["offline"] = self.offline
        policies: dict = {}
        if {"farms", "get_policy", "get_claim"} & self.params:
            try:
                from tests.test_command_centre import make_farms
                farms = make_farms(8)
                policies = {f["policy"]["id"]: f["policy"] for f in farms}
                if "farms" in self.params:
                    kw["farms"] = farms
                if "get_policy" in self.params:
                    kw["get_policy"] = policies.get
            except Exception:  # noqa: BLE001  (fixtures are a convenience, not a requirement)
                pass
        if "get_claim" in self.params and policies:
            try:
                from evals.fixtures.claims import build_claims
                claims = build_claims(policies)
                kw["get_claim"] = claims.get
            except Exception:  # noqa: BLE001
                pass
        return kw

    def _patch_llm(self) -> None:
        try:
            from app.services.agents import llm as llm_mod
            llm_mod.chat_json = lambda *a, **k: None
        except Exception:  # noqa: BLE001
            pass

    def run(self, case: dict) -> dict:
        out = self.fn(case["request"], **self.kwargs)
        if hasattr(out, "model_dump"):
            out = out.model_dump(mode="json")
        elif hasattr(out, "dict"):
            out = out.dict()
        return out
