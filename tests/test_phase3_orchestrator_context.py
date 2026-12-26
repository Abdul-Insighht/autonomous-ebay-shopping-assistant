"""Phase 3 Conversational Orchestrator, ContextBuilder Wiring & Interruption Tests."""

from unittest.mock import AsyncMock, patch

import pytest

from artemis.ai.llm_interview_generator import LLMInterviewGenerator
from backend.ai.llm_gateway import LLMResponse, llm_gateway
from backend.conversation.orchestrator import ConversationalOrchestrator


def _sample_llm_context():
    return {
        "active_task_id": "task-bag-1",
        "current_message": "Nylon",
        "summary": "Buyer is looking for a durable 13-inch laptop bag for daily commute.",
        "summary_task_id": "task-bag-1",
        "preferences": [
            {"preference_key": "preferred_material", "preference_value": "water-resistant"},
            {"preference_key": "budget_style", "preference_value": "value"},
        ],
        "recent_messages": [
            {"role": "USER", "content": "I want to buy Laptop Bag", "task_id": "task-bag-1"},
            {"role": "ASSISTANT", "content": "Which size do you prefer?", "task_id": "task-bag-1"},
            {"role": "USER", "content": "13 in Laptop", "task_id": "task-bag-1"},
            {"role": "ASSISTANT", "content": "Which material do you prefer?", "task_id": "task-bag-1"},
            {"role": "USER", "content": "Nylon", "task_id": "task-bag-1"},
        ],
        "selected_products": [{"item_id": "v1|123|0", "title": "13 in Nylon Backpack", "price": 34.99, "task_id": "task-bag-1"}],
        "search_evidence": {"total_listings": 61814, "task_id": "task-bag-1"},
    }


def test_task_oriented_context_slicing_bounds_payload():
    ctx = _sample_llm_context()
    iv_slice = ConversationalOrchestrator.slice_for_interview(ctx)
    assert len(iv_slice["recent_messages"]) == 4  # bounded to last 4
    assert "preferred_material=water-resistant" in iv_slice["user_preferences"]
    assert "selected_products" not in iv_slice  # not bloated with products

    cmp_slice = ConversationalOrchestrator.slice_for_comparison(ctx)
    assert len(cmp_slice["selected_products"]) == 1
    assert len(cmp_slice["recent_messages"]) == 3


@pytest.mark.asyncio
async def test_llm_interview_generator_receives_context_builder_slice():
    captured = {}

    async def fake_generate(**kwargs):
        captured.update(kwargs)
        return LLMResponse(
            text="Would you prefer a backpack or a slim briefcase for your 13-inch laptop?",
            provider="gemini",
            model="gemini-2.0-flash",
            latency_ms=110.0,
        )

    from artemis.core.config import settings
    with patch.object(settings, "GEMINI_API_KEY", "test-gem-key"), \
         patch.object(llm_gateway, "generate", side_effect=fake_generate):
        q = await LLMInterviewGenerator.generate_interview_question(
            product="Laptop Bag",
            known_requirements={"size": "13 in Laptop"},
            unexplored_aspects=["Type"],
            fallback_question="Which type do you prefer?",
            llm_context=_sample_llm_context(),
        )
    assert "backpack" in q.lower()
    assert "Conversation Summary:" in captured["user_prompt"]
    assert "Saved User Preferences:" in captured["user_prompt"]
    assert "Recent Turns:" in captured["user_prompt"]


def test_mid_interview_interruption_detection_precision():
    active_state = {
        "product": "Laptop Bag",
        "pending_slot": {"field": "type", "aspect_name": "Type", "question": "Which type do you prefer?"},
        "pending_question": {"text": "Which type do you prefer?", "suggested_chips": ["Backpack", "Briefcase"]},
    }
    # Genuine advisory interruptions -> True
    assert ConversationalOrchestrator.is_mid_interview_interruption(
        "What is the difference between backpack and briefcase?", active_state
    )
    assert ConversationalOrchestrator.is_mid_interview_interruption(
        "Actually, can you explain which is better for travel?", active_state
    )
    assert ConversationalOrchestrator.is_mid_interview_interruption(
        "Is nylon waterproof?", active_state
    )

    # Normal slot answers & shopping commands -> False
    assert not ConversationalOrchestrator.is_mid_interview_interruption("13 in Laptop", active_state)
    assert not ConversationalOrchestrator.is_mid_interview_interruption("Nylon", active_state)
    assert not ConversationalOrchestrator.is_mid_interview_interruption("Show me options now", active_state)
    assert not ConversationalOrchestrator.is_mid_interview_interruption("I want to buy Running Shoes", active_state)


@pytest.mark.asyncio
async def test_mid_interview_interruption_preserves_pending_slot_and_constraints():
    active_state = {
        "product": "Laptop Bag",
        "size": "13 in Laptop",
        "pending_slot": {"field": "type", "aspect_name": "Type", "question": "Which type do you prefer?"},
        "pending_question": {"text": "Which type do you prefer?", "suggested_chips": ["Backpack", "Briefcase"]},
        "llm_context": _sample_llm_context(),
    }
    fake_resp = LLMResponse(
        text="Backpacks distribute weight across both shoulders for commuting, while briefcases give a slimmer office look. Which type would you prefer for your 13-inch laptop bag?",
        provider="gemini",
        model="gemini-2.0-flash",
        latency_ms=145.0,
    )
    with patch.object(llm_gateway, "generate", AsyncMock(return_value=fake_resp)):
        res = await ConversationalOrchestrator.handle_mid_interview_interruption(
            "What is the difference between backpack and briefcase?",
            active_state,
        )
    assert res["interruption_handled"] is True
    assert res["consultation_mode"] == "ADVISORY_INTERRUPTION"
    assert res["pending_slot"]["field"] == "type"
    assert res["constraints"]["size"] == "13 in Laptop"
    assert res["suggested_chips"] == ["Backpack", "Briefcase"]
    assert "briefcases" in res["speech_response"].lower()
