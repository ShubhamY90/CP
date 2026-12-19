"""Optional LLM-as-judge for faithfulness and relevance (--judge). Off by default; offline runs never use it.

Uses any OpenAI-compatible endpoint. Configuration, first found wins:
  EVAL_JUDGE_BASE_URL / EVAL_JUDGE_API_KEY / EVAL_JUDGE_MODEL
  LLM_BASE_URL / LLM_API_KEY / LLM_MODEL (environment, then backend/.env)
Ideally the judge is a different, stronger model than the agent's.
"""
from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path
from typing import Any, Optional

PROMPT = """You grade one answer from a crop-insurance claims assistant. Use ONLY the evidence given.
Return JSON {"faithfulness": 0..1, "relevance": 0..1, "reason": "<=30 words"}.
faithfulness: share of the answer's claims that the evidence supports (1 = everything supported; an honest
"not in the documents" when the evidence lacks the answer is 1). relevance: how directly it answers the request."""


def _dotenv() -> dict:
    p = Path(__file__).resolve().parents[1] / ".env"
    out = {}
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


class Judge:
    def __init__(self) -> None:
        env = {**_dotenv(), **os.environ}
        self.base = env.get("EVAL_JUDGE_BASE_URL") or env.get("LLM_BASE_URL") or "https://api.groq.com/openai/v1"
        self.key = env.get("EVAL_JUDGE_API_KEY") or env.get("LLM_API_KEY") or ""
        self.model = env.get("EVAL_JUDGE_MODEL") or env.get("LLM_MODEL") or "llama-3.3-70b-versatile"
        if not self.key:
            raise RuntimeError("no judge API key (set EVAL_JUDGE_API_KEY or LLM_API_KEY)")
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}

    def grade(self, request: str, answer: str, evidence: str) -> Optional[dict[str, Any]]:
        body = {"model": self.model, "temperature": 0, "max_tokens": 200, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": PROMPT},
                             {"role": "user", "content": json.dumps({"request": request, "answer": answer,
                                                                     "evidence": evidence[:6000]})}]}
        req = urllib.request.Request(f"{self.base.rstrip('/')}/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode())
            u = data.get("usage") or {}
            self.usage["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
            self.usage["completion_tokens"] += int(u.get("completion_tokens") or 0)
            self.usage["calls"] += 1
            out = json.loads(data["choices"][0]["message"]["content"])
            return {"judge_faithfulness": float(out["faithfulness"]), "judge_relevance": float(out["relevance"]),
                    "judge_reason": str(out.get("reason", ""))[:200]}
        except Exception as e:  # noqa: BLE001
            return {"judge_error": f"{type(e).__name__}: {e}"[:200]}
