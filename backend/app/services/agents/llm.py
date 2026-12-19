"""Minimal chat client for the agents' short JSON explanations.

Two wire formats, picked per endpoint:
- "openai":  POST {base}/chat/completions with Bearer key (Groq, Gemini's OpenAI endpoint, OpenRouter, Ollama).
- "bedrock": POST {base}/model/{model}/converse with a Bedrock API key as Bearer token
             (Amazon Nova and other Bedrock models that have no Chat Completions support).

A primary endpoint (LLM_*) and an optional fallback (LLM_FALLBACK_*) are tried in that order, each with its
own circuit breaker. Returns None on any problem so callers fall back to deterministic text. The model only
writes short explanations from facts it is given; it never produces a number that is used downstream.
"""
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import quote

import httpx

from app.core.config import settings

log = logging.getLogger(__name__)


@dataclass
class _Endpoint:
    name: str
    provider: str
    base_url: str
    api_key: str
    model: str


def _key_ok(key: str) -> bool:
    k = (key or "").strip().lower()
    return bool(k) and k not in ("dummy", "changeme", "your-key-here") and not k.startswith("your")


def _provider(explicit: str, base_url: str) -> str:
    p = (explicit or "").strip().lower()
    if p in ("openai", "bedrock"):
        return p
    return "bedrock" if "bedrock-runtime" in (base_url or "") else "openai"


def _endpoints() -> list[_Endpoint]:
    eps = []
    if _key_ok(settings.llm_api_key):
        eps.append(_Endpoint("primary", _provider(settings.llm_provider, settings.llm_base_url),
                             settings.llm_base_url, settings.llm_api_key, settings.llm_model))
    if _key_ok(settings.llm_fallback_api_key) and settings.llm_fallback_base_url and settings.llm_fallback_model:
        eps.append(_Endpoint("fallback", _provider(settings.llm_fallback_provider, settings.llm_fallback_base_url),
                             settings.llm_fallback_base_url, settings.llm_fallback_api_key, settings.llm_fallback_model))
    return eps


def configured() -> bool:
    return bool(_endpoints())


def status() -> dict[str, Any]:
    eps = _endpoints()
    return {"configured": bool(eps), "model": settings.llm_model, "base_url": settings.llm_base_url,
            "provider": _provider(settings.llm_provider, settings.llm_base_url),
            "fallback_model": next((e.model for e in eps if e.name == "fallback"), None),
            "last_model": _last["model"], "breaker_open": breaker_open()}


_breakers: dict[str, dict[str, float]] = {}
_last: dict[str, Optional[str]] = {"model": None}


def _brk(name: str) -> dict[str, float]:
    return _breakers.setdefault(name, {"failures": 0, "open_until": 0.0})


def _is_open(name: str) -> bool:
    return time.time() < _brk(name)["open_until"]


def breaker_open() -> bool:
    """True when every configured endpoint has its breaker open (so no LLM call will be attempted)."""
    eps = _endpoints()
    return bool(eps) and all(_is_open(e.name) for e in eps)


def _record(name: str, ok: bool) -> None:
    b = _brk(name)
    if ok:
        b["failures"] = 0
        return
    b["failures"] += 1
    if b["failures"] >= settings.llm_breaker_failures:
        b["open_until"] = time.time() + settings.llm_breaker_cooldown_s
        b["failures"] = 0
        log.warning("LLM circuit breaker (%s) open for %ss after repeated failures", name, settings.llm_breaker_cooldown_s)


_JSON_ONLY = " Respond with only the JSON object: no prose, no code fences."


def _post(ep: _Endpoint, system: str, user: str, max_tokens: int) -> httpx.Response:
    headers = {"Authorization": f"Bearer {ep.api_key}"}
    base = ep.base_url.rstrip("/")
    if ep.provider == "bedrock":
        return httpx.post(
            f"{base}/model/{quote(ep.model, safe='')}/converse", headers=headers,
            json={"system": [{"text": system + _JSON_ONLY}],
                  "messages": [{"role": "user", "content": [{"text": user}]}],
                  "inferenceConfig": {"maxTokens": max_tokens, "temperature": 0.2}},
            timeout=settings.llm_timeout_s)
    return httpx.post(
        f"{base}/chat/completions", headers=headers,
        json={"model": ep.model, "temperature": 0.2, "max_tokens": max_tokens,
              "response_format": {"type": "json_object"},
              "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
        timeout=settings.llm_timeout_s)


def _content(ep: _Endpoint, body: dict) -> str:
    if ep.provider == "bedrock":
        parts = body["output"]["message"]["content"]
        return "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    return body["choices"][0]["message"]["content"]


def _parse(content: str) -> Any:
    content = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        i, j = content.find("{"), content.rfind("}")      # tolerate a stray sentence around the object
        if i == -1 or j <= i:
            raise
        return json.loads(content[i:j + 1])


def _call(ep: _Endpoint, system: str, user: str, max_tokens: int) -> Optional[dict[str, Any]]:
    for attempt in range(2):
        try:
            r = _post(ep, system, user, max_tokens)
            if getattr(r, "status_code", 200) in (429, 500, 502, 503, 504) and attempt == 0:
                time.sleep(1.5)
                continue
            r.raise_for_status()
            data = _parse(_content(ep, r.json()))
            _record(ep.name, True)
            _last["model"] = ep.model
            return data if isinstance(data, dict) else None
        except (httpx.TimeoutException, httpx.TransportError) as e:
            if attempt == 0:
                time.sleep(1.0)
                continue
            log.warning("LLM call to %s failed (%s)", ep.name, type(e).__name__)
        except Exception as e:  # noqa: BLE001
            log.warning("LLM call to %s failed (%s)", ep.name, type(e).__name__)
            break
    _record(ep.name, False)
    return None


def chat_json(system: str, user: str, max_tokens: int = 600) -> Optional[dict[str, Any]]:
    """Ask for a JSON object. None when unconfigured, rate-limited, offline, malformed or every breaker is open.

    Transient failures (timeout, 429, 5xx) are retried once with a short backoff; repeated failures open that
    endpoint's circuit breaker so a dead provider cannot slow every run down. The primary endpoint is tried
    first, then the fallback; if both fail, callers use deterministic text.
    """
    for ep in _endpoints():
        if _is_open(ep.name):
            continue
        out = _call(ep, system, user, max_tokens)
        if out is not None:
            return out
    return None


SYSTEM = (
    "You are one agent in a parametric crop-insurance claims pipeline. Use ONLY the facts in the user "
    "message. Never invent, change or recompute any number, farm or sensor. Reply with a JSON object "
    '{"summary": "<=70 words plain English", "concerns": ["short items, may be empty"]}.'
)


_NUM = re.compile(r"\d[\d,]*\.?\d*")


def _numbers(text: str) -> list[float]:
    out = []
    for m in _NUM.findall(text):
        try:
            out.append(float(m.replace(",", "").rstrip(".")))
        except ValueError:
            pass
    return out


def unsupported_numbers(text: str, facts_json: str) -> list[float]:
    """Numbers in the model's text that do not appear in the facts it was given (small counts excepted)."""
    known = _numbers(facts_json)
    bad = []
    for n in _numbers(text):
        if n <= 10 and n == int(n):
            continue
        if not any(abs(n - k) <= max(0.06, 0.005 * abs(k)) for k in known):
            bad.append(n)
    return bad


def narrate(role: str, facts: dict[str, Any]) -> Optional[dict[str, Any]]:
    facts_json = json.dumps(facts, default=str)[:6000]
    out = chat_json(f"{SYSTEM} Your role: {role}.", facts_json)
    if not out or not isinstance(out.get("summary"), str):
        return None
    text = out["summary"] + " " + " ".join(str(c) for c in (out.get("concerns") or []) if isinstance(out.get("concerns"), list))
    bad = unsupported_numbers(text, facts_json)
    if bad:
        log.warning("LLM text rejected: numbers not in the facts: %s", bad[:5])
        return None
    concerns = out.get("concerns")
    return {"summary": out["summary"].strip()[:600],
            "concerns": [str(c)[:200] for c in concerns][:5] if isinstance(concerns, list) else []}


LANGS = {"hi": "Hindi", "mr": "Marathi"}
_cache: dict[tuple[str, str], str] = {}
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")      # Devanagari digits → 0-9, to match the rest of the page


def translate(text: str, lang: str) -> Optional[str]:
    """Translate free text into Hindi or Marathi. None means "show the original".

    Digits are normalised to 0-9, then numbers, rupee amounts, ids and dates must match the source:
    any number that is not in the source text makes the translation be thrown away. Real results and
    rejected ones are cached per (text, language); a failed call (rate limit, outage) is not, so it is retried.
    """
    if lang not in LANGS or not text or not text.strip():
        return None
    key = (lang, text)
    if key in _cache:
        return _cache[key] or None
    out = chat_json(
        f"Translate the user's text into simple, natural {LANGS[lang]} that a farmer can understand. Keep every number, "
        "rupee amount, id, date and unit exactly as written, and write digits as 0-9. Do not add or remove information. "
        'Reply with JSON {"text": "<translation>"}.', text[:1500])
    if out is None:                       # unavailable right now: show the original, try again next time
        return None
    result = out.get("text") if isinstance(out, dict) else None
    result = result.translate(_DIGITS).strip() if isinstance(result, str) else ""
    if not result or unsupported_numbers(result, text):
        _cache[key] = ""
        return None
    _cache[key] = result[:2000]
    return _cache[key]
