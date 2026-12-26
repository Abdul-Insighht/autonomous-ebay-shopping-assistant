"""Phase 2 Unified LLM Gateway unit & regression tests."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from backend.ai.llm_gateway import LLMTaskTier, UnifiedLLMGateway, llm_gateway


@pytest.mark.asyncio
async def test_shared_http_client_pooling_and_cleanup():
    await llm_gateway.close_http_client()
    c1 = llm_gateway.get_http_client()
    c2 = llm_gateway.get_http_client()
    assert c1 is c2
    assert not c1.is_closed
    await llm_gateway.close_http_client()
    assert llm_gateway._client is None


def test_task_tier_routing_puts_gemini_first():
    from artemis.core.config import settings
    assert settings.GEMINI_CORE_MODEL == "gemini-3.8-flash"
    assert settings.GEMINI_LIVE_MODEL == "gemini-3.8-live"

    fast_routes = UnifiedLLMGateway._build_route(LLMTaskTier.FAST)
    reasoning_routes = UnifiedLLMGateway._build_route(LLMTaskTier.REASONING)
    complex_routes = UnifiedLLMGateway._build_route(LLMTaskTier.COMPLEX)

    if fast_routes:
        assert fast_routes[0][0] == "gemini"
        assert fast_routes[0][1] == settings.GEMINI_LITE_MODEL
    if reasoning_routes:
        assert reasoning_routes[0][0] == "gemini"
        assert reasoning_routes[0][1] == settings.GEMINI_CORE_MODEL
    if complex_routes:
        assert complex_routes[0][0] == "gemini"
        assert complex_routes[0][2] >= 5.0


@pytest.mark.asyncio
async def test_circuit_breaker_falls_back_cleanly_without_repeat_stall():
    llm_gateway.reset_circuit_breakers()

    async def fake_gemini(**kwargs):
        return "", 503

    async def fake_openai(**kwargs):
        return '{"ok": true, "via": "backup"}', 200

    from artemis.core.config import settings
    with patch.object(settings, "GEMINI_API_KEY", "test-gem-key"), \
         patch.object(settings, "OPENAI_API_KEY", "test-oai-key"), \
         patch.object(settings, "ALLOW_OPENAI_FALLBACK", True), \
         patch.object(UnifiedLLMGateway, "_call_gemini", side_effect=fake_gemini) as mock_gem, \
         patch.object(UnifiedLLMGateway, "_call_openai_compat", side_effect=fake_openai) as mock_oai:
        resp1 = await llm_gateway.generate(
            system_prompt="sys",
            user_prompt="usr",
            tier=LLMTaskTier.REASONING,
            response_json=True,
            allow_openai_fallback=True,
            caller="test_cb",
        )
        assert resp1 is not None
        assert resp1.used_fallback is True
        assert resp1.parsed_json == {"ok": True, "via": "backup"}
        assert mock_gem.call_count == 2  # both gemini-3.8-flash & gemini-3.5-flash-lite tried once
        assert mock_oai.call_count == 1

        # Second call skips both backed-off Gemini models immediately (0 Gemini calls, straight to backup!)
        resp2 = await llm_gateway.generate(
            system_prompt="sys",
            user_prompt="usr",
            tier=LLMTaskTier.REASONING,
            response_json=True,
            allow_openai_fallback=True,
            caller="test_cb",
        )
        assert resp2 is not None
        assert mock_gem.call_count == 2
        assert mock_oai.call_count == 2

    llm_gateway.reset_circuit_breakers()
    await llm_gateway.close_http_client()
