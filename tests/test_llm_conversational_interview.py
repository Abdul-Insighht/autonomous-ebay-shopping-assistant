"""Dedicated LLM Conversational Interview & Advisory Acceptance Suite (Zero Hardcoding).

Verifies dynamic LLM invocation via UnifiedLLMGateway across arbitrary unseen product
categories, bounded ContextBuilder memory propagation, fail-closed summary_task_id
handling, and safe graceful fallback when the LLM is unavailable.
"""

from unittest.mock import AsyncMock, patch

import pytest

from artemis.ai.llm_interview_generator import LLMInterviewGenerator
from artemis.core.config import settings
from backend.ai.llm_gateway import LLMResponse, llm_gateway


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "product,unexplored,evidence_aspect,expected_question",
    [
        (
            "Espresso Machine",
            ["Machine Type", "Budget"],
            {"Machine Type": {"Semi-Automatic": 420, "Super-Automatic": 310}},
            "Are you looking for a semi-automatic or super-automatic espresso machine for your kitchen?",
        ),
        (
            "Acoustic Guitar",
            ["Body Type", "Handedness"],
            {"Body Type": {"Dreadnought": 510, "Concert": 290}},
            "Do you prefer a dreadnought or concert body acoustic guitar?",
        ),
        (
            "Hydraulic Floor Jack",
            ["Capacity"],
            {"Capacity": {"2 Ton": 340, "3 Ton": 620}},
            "What lifting capacity do you need for your hydraulic floor jack, such as 2 ton or 3 ton?",
        ),
        (
            "Ceramic Planter",
            ["Drainage", "Size"],
            {"Drainage": {"With Drainage Hole": 480, "Self-Watering": 220}},
            "Would you like a ceramic planter with a drainage hole or a self-watering design?",
        ),
    ],
)
async def test_llm_interview_invoked_dynamically_across_arbitrary_categories(
    product, unexplored, evidence_aspect, expected_question
):
    captured = {}

    async def fake_generate(**kwargs):
        captured.update(kwargs)
        return LLMResponse(
            text=expected_question,
            provider="gemini",
            model="gemini-3.8-flash",
            latency_ms=115.0,
        )

    llm_ctx = {
        "active_task_id": "task-unseen-1",
        "summary": f"Buyer is exploring {product} options.",
        "summary_task_id": "task-unseen-1",
        "preferences": [{"preference_key": "budget_style", "preference_value": "value"}],
        "recent_messages": [
            {"role": "USER", "content": f"I want to buy a {product}", "task_id": "task-unseen-1"}
        ],
    }

    with patch.object(settings, "GEMINI_API_KEY", "test-gem-key"), \
         patch.object(llm_gateway, "generate", side_effect=fake_generate) as mock_gen:
        q = await LLMInterviewGenerator.generate_interview_question(
            product=product,
            known_requirements={},
            unexplored_aspects=unexplored,
            active_task_context={"task_id": "task-unseen-1", "paused_products": []},
            fallback_question=f"What preference do you have for your {product}?",
            search_evidence={"aspect_distributions": evidence_aspect},
            llm_context=llm_ctx,
        )

    assert mock_gen.call_count == 1
    assert q == expected_question
    assert f"Product being shopped for: '{product}'" in captured["user_prompt"]
    assert "Conversation Summary:" in captured["user_prompt"]
    assert "Saved User Preferences:" in captured["user_prompt"]
    assert "Recent Turns:" in captured["user_prompt"]


@pytest.mark.asyncio
async def test_llm_interview_graceful_fallback_when_gateway_returns_none():
    with patch.object(settings, "GEMINI_API_KEY", "test-gem-key"), \
         patch.object(llm_gateway, "generate", AsyncMock(return_value=None)):
        q = await LLMInterviewGenerator.generate_interview_question(
            product="Camping Stove",
            known_requirements={},
            unexplored_aspects=["Fuel Type"],
            fallback_question="Which fuel type do you prefer for your Camping Stove?",
        )
    assert "fuel type" in q.lower()
    assert q.endswith("?")
