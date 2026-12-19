import os
# gRPC's default DNS resolver hangs forever on some macOS/Python 3.14 setups, which
# froze every Firestore call. Must be set before grpc is first imported.
os.environ.setdefault("GRPC_DNS_RESOLVER", "native")
from contextlib import asynccontextmanager

from app.core.logging import RequestContextMiddleware, setup_logging

setup_logging()   # before the routers import, so their start-up logs are structured too

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.ratelimit import AgentRateLimitMiddleware

# Import routers
from app.api.auth import router as auth_router
from app.api.farmers import router as farmers_router
from app.api.claims import router as claims_router
from app.api.command import router as command_router
from app.api.backtest import router as backtest_router
from app.api.agents import router as agents_router, knowledge_router
from app.api.my_claims import router as my_claims_router
from app.api.basis_risk import router as basis_risk_router
from app.api.claim_requests import router as claim_requests_router, farmer_router as my_claim_requests_router
from app.api.policies import router as policies_router, admin_router
from app.api.geo import router as geo_router
from app.api.simulation import router as simulation_router
from app.api.sensors import router as sensors_router
from app.api.risk import router as risk_router
from app.api.premium import router as premium_router
from app.api.audit import router as audit_router
from app.api.health import router as health_router


def _warm_models() -> None:
    """Train/cache the LightGBM sensor model in the background so the first slider move is fast."""
    import threading

    def warm() -> None:
        try:
            from app.services.fault_detection import get_trained_model
            get_trained_model()
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=warm, daemon=True).start()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _warm_models()
    yield


app = FastAPI(title="ClaimPilot API", version="2.0.0 - Firebase", lifespan=lifespan)

# The last middleware added runs first: request ids wrap everything, and CORS headers reach 429s too.
app.add_middleware(AgentRateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Retry-After"],
)
app.add_middleware(RequestContextMiddleware)

app.include_router(health_router)

app.include_router(auth_router)
app.include_router(farmers_router)
app.include_router(policies_router)
app.include_router(admin_router)
app.include_router(geo_router)
app.include_router(simulation_router)
app.include_router(sensors_router)
app.include_router(risk_router)
app.include_router(claims_router)
app.include_router(command_router)
app.include_router(backtest_router)
app.include_router(agents_router)
app.include_router(knowledge_router)
app.include_router(my_claims_router)
app.include_router(basis_risk_router)
app.include_router(claim_requests_router)
app.include_router(my_claim_requests_router)
app.include_router(premium_router)
app.include_router(audit_router)
