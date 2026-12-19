"""Health endpoints for load balancers, uptime checks and deploys.

GET /health/live    the process is up and serving (no dependencies checked). Use for restarts.
GET /health/ready   dependencies are usable: Firestore answers and the knowledge index is loaded.
                    503 when not. Also reports LLM mode and whether the sensor model is warm.
GET|HEAD /health/keepalive   for an uptime pinger (e.g. UptimeRobot) that keeps a free Render
                    instance awake: no dependencies checked, tiny body, accepts HEAD.
GET /health, /api/health   older names, kept for existing monitors and the frontend.
"""
from __future__ import annotations

import concurrent.futures
import os
import threading
import time
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter(tags=["health"])

SERVICE = "claimpilot-api"
VERSION = os.getenv("APP_VERSION", "2.0.0")
GIT_SHA = (os.getenv("GIT_SHA") or os.getenv("RENDER_GIT_COMMIT") or "unknown")[:12]
STARTED = time.time()

_FIRESTORE_TIMEOUT_S = float(os.getenv("READY_FIRESTORE_TIMEOUT_S", "3"))
_CACHE_S = 10.0
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="readiness")
_cache: dict[str, Any] = {"at": 0.0, "firestore": None}
_lock = threading.Lock()


def _base() -> dict[str, Any]:
    return {"service": SERVICE, "version": VERSION, "git_sha": GIT_SHA,
            "uptime_s": round(time.time() - STARTED, 1)}


def _check_firestore() -> dict[str, Any]:
    from app.core import firebase_auth
    db = firebase_auth.db
    if db is None:
        return {"ok": False, "error": "Firebase Admin SDK not initialised (check credentials)"}
    start = time.perf_counter()
    fut = _pool.submit(lambda: list(db.collection("users").limit(1).stream(timeout=_FIRESTORE_TIMEOUT_S)))
    try:
        fut.result(timeout=_FIRESTORE_TIMEOUT_S + 0.5)
    except concurrent.futures.TimeoutError:
        return {"ok": False, "error": f"timed out after {_FIRESTORE_TIMEOUT_S}s"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__}
    return {"ok": True, "ms": round((time.perf_counter() - start) * 1000, 1)}


def _firestore_cached() -> dict[str, Any]:
    with _lock:
        if _cache["firestore"] is not None and time.time() - _cache["at"] < _CACHE_S:
            return _cache["firestore"]
    result = _check_firestore()
    with _lock:
        _cache.update(at=time.time(), firestore=result)
    return result


def _check_knowledge() -> dict[str, Any]:
    try:
        from app.services.knowledge import retriever
        chunks = retriever.stats()["chunks"]
        return {"ok": chunks > 0, "chunks": chunks}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__}


def _llm_mode() -> dict[str, Any]:
    try:
        from app.services.agents import llm
        if not llm.configured():
            return {"mode": "deterministic", "detail": "no LLM_API_KEY; agents use templated text"}
        return {"mode": "breaker_open" if llm.breaker_open() else "llm", "model": llm.settings.llm_model}
    except Exception as exc:  # noqa: BLE001
        return {"mode": "unknown", "error": type(exc).__name__}


def _sensor_model() -> dict[str, Any]:
    try:
        from app.services.fault_detection import get_trained_model
        return {"warm": get_trained_model.cache_info().currsize > 0}
    except Exception as exc:  # noqa: BLE001
        return {"warm": False, "error": type(exc).__name__}


@router.get("/health/live")
def live() -> dict[str, Any]:
    return {"status": "ok", **_base()}


@router.api_route("/health/keepalive", methods=["GET", "HEAD"])
def keepalive() -> dict[str, str]:
    """Cheap ping for uptime monitors. UptimeRobot sends HEAD by default, so HEAD must answer 200."""
    return {"status": "ok"}


@router.get("/health/ready")
def ready() -> JSONResponse:
    checks = {
        "firestore": _firestore_cached(),
        "knowledge_index": _check_knowledge(),
        "llm": _llm_mode(),             # informational: deterministic mode is a supported state
        "sensor_model": _sensor_model(),  # informational: warms in the background after start
    }
    ok = checks["firestore"]["ok"] and checks["knowledge_index"]["ok"]
    return JSONResponse({"status": "ok" if ok else "unavailable", **_base(), "checks": checks},
                        status_code=200 if ok else 503)


@router.get("/health")
@router.get("/api/health")
def health() -> dict[str, Any]:
    """Older liveness names, kept for existing monitors."""
    return {"status": "ok", **_base(), "database": "firebase"}
