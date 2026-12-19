import logging
from typing import Union, Any
import json
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./paratrust.db"
    secret_key: str = "change-me-in-dev-only"
    access_token_minutes: int = 60
    firebase_credentials_path: str = "firebase-credentials.json"
    cors_origins: Union[list[str], str] = [
        "http://localhost:5173",
        "https://farm-settle-deploy.vercel.app",
        "https://farmsettle-backend.onrender.com"
    ]
    simulation_seed: int = 42
    cloudinary_url: str = ""
    # Stage 7 agents: an OpenAI-compatible chat endpoint or Amazon Bedrock (Converse API with a Bedrock API key).
    # llm_provider: "openai" | "bedrock" | "" (auto: "bedrock" when the URL is a bedrock-runtime one).
    # A missing or dummy key simply switches the agents to deterministic, templated explanations.
    llm_provider: str = ""
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str = ""
    llm_model: str = "llama-3.3-70b-versatile"
    # Optional second endpoint, tried when the primary fails or its breaker is open (e.g. Gemini behind Bedrock).
    llm_fallback_provider: str = ""
    llm_fallback_base_url: str = ""
    llm_fallback_api_key: str = ""
    llm_fallback_model: str = ""
    llm_timeout_s: float = 20.0
    agent_payout_budget: float = 5_000_000.0     # per-run payout budget checked by Compliance
    payment_mode: str = "sim"                    # sim | razorpay_test | razorpay_live
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""
    premium_rate: float = 0.03                   # premium = sum_insured * rate
    agent_large_claim: float = 50_000.0          # claims at/above this are flagged "large"
    # Agentic workflow: tools, failure handling and checkpoints
    weather_timeout_s: float = 12.0              # per call to the weather API
    agent_tool_timeout_s: float = 30.0           # any single tool call
    agent_tool_retries: int = 3                  # attempts for transient tool failures (timeouts, 429, 5xx)
    agent_run_budget_s: float = 120.0            # wall-clock budget for one run
    agent_max_steps: int = 14                    # node visits per run before it is stopped
    agent_checkpoint_path: str = "data/agent_checkpoints.sqlite"   # "" keeps checkpoints in memory
    llm_breaker_failures: int = 3                # consecutive LLM failures that open the circuit breaker
    llm_breaker_cooldown_s: float = 300.0

    @field_validator("cors_origins", mode="after")
    @classmethod
    def assemble_cors_origins(cls, v: Any) -> list[str]:
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                try:
                    return json.loads(v)
                except Exception:
                    pass
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v


settings = Settings()
