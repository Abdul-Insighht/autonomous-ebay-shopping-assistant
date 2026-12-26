"""Unified LLM Gateway for ARTEMIS.

Provides:
- A single shared, long-lived pooled ``httpx.AsyncClient`` (with FastAPI lifespan
  cleanup and safe event-loop recreation for test suites).
- Task-tier model routing (``FAST``, ``REASONING``, ``COMPLEX``) with Gemini
  Flash as the unified primary backend provider and controlled fallback.
- Per-provider circuit-breaker backoff so a down or rate-limited provider never
  causes repeated multi-second stalls on every turn.
- Structured JSON response parsing and per-call latency/provider telemetry.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

import httpx

from artemis.core.config import settings
from artemis.core.logger import get_logger

logger = get_logger("llm_gateway")


class LLMTaskTier(str, Enum):
    FAST = "fast"
    REASONING = "reasoning"
    COMPLEX = "complex"


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    latency_ms: float
    used_fallback: bool = False
    parsed_json: Optional[Dict[str, Any]] = None
    tier: str = "reasoning"


class UnifiedLLMGateway:
    """Shared async HTTP client + unified provider routing & circuit breaker."""

    _client: Optional[httpx.AsyncClient] = None
    _client_loop_id: Optional[int] = None
    _provider_backoff_until: Dict[str, float] = {}

    @classmethod
    def _http2_available(cls) -> bool:
        try:
            import h2  # noqa: F401
            return True
        except Exception:
            return False

    @classmethod
    def get_http_client(cls) -> httpx.AsyncClient:
        """Return the shared pooled AsyncClient, recreating safely if the event loop changed."""
        try:
            loop_id = id(asyncio.get_running_loop())
        except RuntimeError:
            loop_id = None

        if (
            cls._client is None
            or cls._client.is_closed
            or (loop_id is not None and cls._client_loop_id != loop_id)
        ):
            limits = httpx.Limits(
                max_connections=40,
                max_keepalive_connections=20,
                keepalive_expiry=60.0,
            )
            cls._client = httpx.AsyncClient(
                limits=limits,
                http2=cls._http2_available(),
                timeout=httpx.Timeout(10.0, connect=3.0),
            )
            cls._client_loop_id = loop_id
        return cls._client

    @classmethod
    async def close_http_client(cls) -> None:
        """Close the shared AsyncClient cleanly on FastAPI shutdown."""
        if cls._client is not None and not cls._client.is_closed:
            try:
                await cls._client.aclose()
            except Exception:
                pass
        cls._client = None
        cls._client_loop_id = None

    @classmethod
    def reset_circuit_breakers(cls) -> None:
        cls._provider_backoff_until.clear()

    @classmethod
    def _is_backed_off(cls, provider_key: str) -> bool:
        return time.time() < cls._provider_backoff_until.get(provider_key, 0.0)

    @classmethod
    def _trip_backoff(cls, provider_key: str, status_code: Optional[int] = None) -> None:
        if status_code in {401, 403}:
            duration = 3600.0
        elif status_code == 429:
            duration = 45.0
        else:
            duration = 30.0
        cls._provider_backoff_until[provider_key] = time.time() + duration

    @classmethod
    def _clear_backoff(cls, provider_key: str) -> None:
        cls._provider_backoff_until.pop(provider_key, None)

    @classmethod
    def _build_route(
        cls,
        tier: LLMTaskTier,
        model_override: Optional[str] = None,
        allow_openai_fallback: bool = True,
    ) -> List[Tuple[str, str, float]]:
        """Build ordered list of (provider, model_name, timeout_seconds) for a task tier."""
        gemini_core = getattr(settings, "GEMINI_CORE_MODEL", "") or "gemini-3.8-flash"
        gemini_lite = getattr(settings, "GEMINI_LITE_MODEL", "") or gemini_core
        openai_model = getattr(settings, "OPENAI_MODEL", "") or "meta-llama/Llama-3.3-70B-Instruct"
        global_openai_allowed = getattr(settings, "ALLOW_OPENAI_FALLBACK", True)

        routes: List[Tuple[str, str, float]] = []
        has_gemini = bool(getattr(settings, "GEMINI_API_KEY", ""))
        has_openai = bool(getattr(settings, "OPENAI_API_KEY", "")) and allow_openai_fallback and global_openai_allowed

        if model_override and has_gemini:
            routes.append(("gemini", model_override, 2.5 if tier == LLMTaskTier.FAST else 4.0))

        if tier == LLMTaskTier.FAST:
            if has_gemini:
                for m in (gemini_lite, gemini_core):
                    if not any(r[1] == m for r in routes):
                        routes.append(("gemini", m, 2.5))
            if has_openai:
                routes.append(("openai_compat", openai_model, 3.0))
        elif tier == LLMTaskTier.COMPLEX:
            if has_gemini:
                for m in (gemini_core, gemini_lite):
                    if not any(r[1] == m for r in routes):
                        routes.append(("gemini", m, 5.0))
            if has_openai:
                routes.append(("openai_compat", openai_model, 5.0))
        else:  # REASONING
            if has_gemini:
                for m in (gemini_core, gemini_lite):
                    if not any(r[1] == m for r in routes):
                        routes.append(("gemini", m, 3.5))
            if has_openai:
                routes.append(("openai_compat", openai_model, 3.5))

        return routes

    @staticmethod
    def _extract_json(raw_text: str) -> Optional[Dict[str, Any]]:
        if not raw_text:
            return None
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE | re.MULTILINE).strip()
        try:
            obj = json.loads(cleaned)
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    @classmethod
    async def generate(
        cls,
        *,
        system_prompt: str,
        user_prompt: str,
        tier: LLMTaskTier = LLMTaskTier.REASONING,
        temperature: float = 0.2,
        max_tokens: int = 250,
        response_json: bool = False,
        model_override: Optional[str] = None,
        allow_openai_fallback: bool = True,
        timeout_override: Optional[float] = None,
        caller: str = "unknown",
    ) -> Optional[LLMResponse]:
        """Execute a unified text or structured-JSON LLM call with pooling, routing, and telemetry."""
        routes = cls._build_route(
            tier=tier,
            model_override=model_override,
            allow_openai_fallback=allow_openai_fallback,
        )
        if not routes:
            return None

        client = cls.get_http_client()
        for idx, (provider, model_name, default_timeout) in enumerate(routes):
            cb_key = f"{provider}:{model_name}"
            if cls._is_backed_off(cb_key) or cls._is_backed_off(provider):
                continue

            timeout_s = float(timeout_override) if timeout_override is not None else default_timeout
            t0 = time.perf_counter()
            try:
                if provider == "gemini":
                    raw_text, status = await cls._call_gemini(
                        client=client,
                        model=model_name,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        response_json=response_json,
                        timeout_s=timeout_s,
                        tier=tier,
                    )
                else:
                    raw_text, status = await cls._call_openai_compat(
                        client=client,
                        model=model_name,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        timeout_s=timeout_s,
                    )

                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                if status == 200 and raw_text:
                    parsed = cls._extract_json(raw_text) if response_json else None
                    if response_json and parsed is None:
                        logger.debug(f"[LLM_CALL] caller={caller} {provider}/{model_name} invalid JSON ({latency_ms}ms)")
                        continue
                    cls._clear_backoff(cb_key)
                    cls._clear_backoff(provider)
                    used_fb = idx > 0
                    logger.info(
                        f"[LLM_CALL] caller={caller} tier={tier.value} provider={provider} "
                        f"model={model_name} latency_ms={latency_ms} fallback={used_fb}"
                    )
                    return LLMResponse(
                        text=raw_text,
                        provider=provider,
                        model=model_name,
                        latency_ms=latency_ms,
                        used_fallback=used_fb,
                        parsed_json=parsed,
                        tier=tier.value,
                    )

                if status in {401, 403}:
                    cls._trip_backoff(provider, status)
                elif status in {429, 500, 502, 503, 504}:
                    cls._trip_backoff(cb_key, status)
                logger.debug(
                    f"[LLM_CALL] caller={caller} {provider}/{model_name} HTTP {status} ({latency_ms}ms)"
                )
            except Exception as exc:
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                cls._trip_backoff(cb_key)
                logger.debug(
                    f"[LLM_CALL] caller={caller} {provider}/{model_name} failed ({latency_ms}ms): {exc}"
                )

        return None

    @classmethod
    async def generate_multimodal_json(
        cls,
        *,
        parts: List[Dict[str, Any]],
        tier: LLMTaskTier = LLMTaskTier.FAST,
        temperature: float = 0.0,
        timeout_s: float = 3.5,
        caller: str = "vision",
    ) -> Optional[Dict[str, Any]]:
        """Execute a Gemini multimodal JSON request over the shared pooled HTTP client."""
        if not getattr(settings, "GEMINI_API_KEY", "") or cls._is_backed_off("gemini"):
            return None

        routes = [r for r in cls._build_route(tier=tier, allow_openai_fallback=False) if r[0] == "gemini"]
        client = cls.get_http_client()
        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
            },
        }
        for _, model_name, _ in routes:
            cb_key = f"gemini:{model_name}"
            if cls._is_backed_off(cb_key):
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
            t0 = time.perf_counter()
            try:
                resp = await client.post(
                    url,
                    headers={"x-goog-api-key": settings.GEMINI_API_KEY},
                    json=payload,
                    timeout=timeout_s,
                )
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                if resp.status_code == 200:
                    data = resp.json()
                    text = data["candidates"][0]["content"]["parts"][0]["text"]
                    parsed = cls._extract_json(text)
                    if parsed is not None:
                        cls._clear_backoff(cb_key)
                        logger.info(
                            f"[LLM_CALL] caller={caller} tier={tier.value} provider=gemini "
                            f"model={model_name} latency_ms={latency_ms} multimodal=True"
                        )
                        return parsed
                elif resp.status_code in {401, 403}:
                    cls._trip_backoff("gemini", resp.status_code)
                    break
                elif resp.status_code in {429, 500, 502, 503, 504}:
                    cls._trip_backoff(cb_key, resp.status_code)
            except Exception as exc:
                cls._trip_backoff(cb_key)
                logger.debug(f"[LLM_CALL] caller={caller} multimodal {model_name} failed: {exc}")
        return None

    @staticmethod
    async def _call_gemini(
        *,
        client: httpx.AsyncClient,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        response_json: bool,
        timeout_s: float,
        tier: LLMTaskTier = LLMTaskTier.REASONING,
    ) -> Tuple[str, int]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        parts = []
        if system_prompt:
            parts.append({"text": system_prompt})
        parts.append({"text": user_prompt})
        gen_cfg: Dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        if response_json:
            gen_cfg["responseMimeType"] = "application/json"
        # Apply tiered thinking effort on Gemini 3.x Flash models (LOW for fast, HIGH for complex)
        # Gemini 3.x counts thinking tokens toward maxOutputTokens, so ensure adequate headroom.
        if re.search(r"gemini-(?:2\.5|3\.)", model, re.IGNORECASE):
            _effort_map = {
                LLMTaskTier.FAST: ("LOW", 512),
                LLMTaskTier.REASONING: ("MEDIUM", 1024),
                LLMTaskTier.COMPLEX: ("HIGH", 2048),
            }
            _level, _min_tokens = _effort_map.get(tier, ("LOW", 512))
            gen_cfg["thinkingConfig"] = {"thinkingLevel": _level}
            gen_cfg["maxOutputTokens"] = max(int(max_tokens), _min_tokens)
        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": gen_cfg,
        }
        resp = await client.post(
            url,
            headers={"x-goog-api-key": settings.GEMINI_API_KEY},
            json=payload,
            timeout=timeout_s,
        )
        if resp.status_code != 200:
            return "", resp.status_code
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            return "", 200
        content_parts = candidates[0].get("content", {}).get("parts") or []
        text = content_parts[0].get("text", "").strip() if content_parts else ""
        return text, 200

    @staticmethod
    async def _call_openai_compat(
        *,
        client: httpx.AsyncClient,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        timeout_s: float,
    ) -> Tuple[str, int]:
        api_url = f"{settings.OPENAI_BASE_URL.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
            "Content-Type": "application/json",
        }
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        resp = await client.post(api_url, headers=headers, json=payload, timeout=timeout_s)
        if resp.status_code != 200:
            return "", resp.status_code
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            return "", 200
        text = choices[0].get("message", {}).get("content", "").strip()
        return text, 200


llm_gateway = UnifiedLLMGateway
