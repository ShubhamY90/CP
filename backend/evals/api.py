"""Optional FastAPI router for the eval results. Not mounted by default; to expose it, add to app/main.py:

    from evals.api import router as evals_router
    app.include_router(evals_router)
"""
import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse

from app.core.deps import require_role
from app.models.user import UserRole

RESULTS = Path(__file__).resolve().parent / "results"
router = APIRouter(prefix="/api/evals", tags=["evals"])
READ = require_role(UserRole.insurer, UserRole.admin, UserRole.auditor)


def _read(name: str) -> dict:
    p = RESULTS / name
    if not p.exists():
        raise HTTPException(status_code=404, detail="No eval results yet. Run python -m evals.run_evals")
    return json.loads(p.read_text())


@router.get("/latest")
def latest(current_user=Depends(READ)):
    return _read("latest.json")


@router.get("/runs")
def runs(current_user=Depends(READ)):
    out = []
    for p in sorted(RESULTS.glob("2*.json"))[-30:]:
        r = json.loads(p.read_text())
        out.append({"file": p.name, "run_at": r.get("run_at"), "adapter": r.get("adapter"), "summary": r.get("summary"),
                    "gates_passed": r.get("gates_passed")})
    return out


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(current_user=Depends(READ)):
    p = RESULTS / "dashboard.html"
    if not p.exists():
        raise HTTPException(status_code=404, detail="No dashboard yet. Run python -m evals.run_evals")
    return p.read_text()
