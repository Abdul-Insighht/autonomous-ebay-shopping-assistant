"""Acceptance Tests for Conversational Buying Advisor & Recommendation Intelligence Milestone.

Verifies:
1. Universal Buying Advisor Policy & intent routing (BUYING_ADVICE, SEARCH, COMPARE, PURCHASE, INTERVIEW).
2. Budget is strictly a hard price ceiling (price_max), NEVER a product specification aspect.
3. Hard constraints vs soft preferences separation (missing soft preferences never reject a listing).
4. Multi-signal product classifier (complete product mentioning internal components is NOT a component;
   parts-only, incomplete, component, and accessory listings are accurately distinguished).
5. All 6 compulsory user journeys:
   - "I want an HP EliteBook" -> useful guidance
   - "My budget is $250; which model is best?" -> model & spec advice first
   - "Find available options" -> real eBay search trigger
   - "This one has 8GB RAM; is it good?" -> advisory answer, not automatic rejection
   - "Find something better" -> compare existing results first
   - "Buy this one" -> gated purchase confirmation (order_placed=False without authorized checkout)
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from artemis.ai.constraint_parser import ConstraintParser
from artemis.ebay.validator import ItemValidator
from backend.ai.llm_gateway import LLMResponse
from backend.conversation.orchestrator import BUYING_ADVISOR_POLICY, ConversationalOrchestrator
from backend.domain.recommendation_integrity import RecommendationIntegrityEngine
from backend.filters.runtime_policy import normalize_constraints


def test_budget_is_price_max_never_aspect():
    """Budget expressions become price_max and are stripped from aspect_filters."""
    p1 = ConstraintParser._deterministic_fallback("in $250 budget tell the best specification and model of laptop")
    assert p1["price_max"] == 250.0
    assert "Budget" not in (p1.get("aspect_filters") or {})

    p2 = ConstraintParser._deterministic_fallback("My budget is $250; which model is best?")
    assert p2["price_max"] == 250.0

    # Even if an LLM mistakenly emits Budget inside aspect_filters, normalize_constraints promotes & strips it
    norm = normalize_constraints(
        {"search_query": "HP EliteBook laptop", "aspect_filters": {"Budget": [250.0], "RAM Size": ["16 GB"]}},
        "HP EliteBook laptop in $250 budget",
    )
    assert norm["price_max"] == 250.0
    assert "Budget" not in norm["aspect_filters"]
    assert "budget" not in norm["aspect_filters"]


def test_recommendation_integrity_separates_budget_and_soft_preferences():
    """Budget evaluates against price; missing soft preferences never reject an eligible listing."""
    listing = {
        "itemId": "v1|840g8|0",
        "title": "HP EliteBook 840 G8 14\" FHD Core i5-1145G7 16GB RAM 256GB NVMe SSD Win 11 Pro",
        "price": {"value": "247.99", "currency": "USD"},
        "condition": "Very Good - Refurbished",
        "conditionId": "2020",
        "localizedAspects": [
            {"name": "Brand", "value": "HP"},
            {"name": "RAM Size", "value": "16 GB"},
            {"name": "SSD Capacity", "value": "256 GB"},
        ],
    }
    constraints = {
        "price_max": 250.0,
        "brand": "HP",
        "aspect_filters": {"Budget": [250.0], "RAM Size": ["16 GB"]},
        "soft_preferences": {"SSD Capacity": ["512 GB"], "Battery Health": ["80%+"]},
    }
    audit = RecommendationIntegrityEngine.verify_listing(listing, constraints)
    assert audit["verdict"] == "PASS"
    assert audit["budget_status"] == "PASS"
    assert "price_max" in audit["verified_constraints"]
    assert "SSD Capacity" in audit["soft_preference_missing"]
    assert "Battery Health" in audit["soft_preference_missing"]

    # Over-budget listing fails budget_status cleanly
    over_budget = dict(listing, price={"value": "295.00", "currency": "USD"})
    audit_over = RecommendationIntegrityEngine.verify_listing(over_budget, constraints)
    assert audit_over["verdict"] == "FAIL"
    assert audit_over["budget_status"] == "FAIL"


def test_multisignal_product_classifier():
    """Complete laptops mentioning CPU/RAM/SSD are classified complete; parts/incomplete/components are distinguished."""
    complete_laptop = {
        "title": "HP ELITEBOOK 840 G5 Laptop w/ Intel Core i7-8650U 1.90 GHz + 16GB RAM 256GB SSD Win 11",
        "condition": "Used",
        "conditionId": "3000",
        "categoryPath": "Computers/Tablets & Networking|Laptops & Netbooks|PC Laptops & Netbooks",
    }
    assert ItemValidator.classify_listing_scope(
        complete_laptop["title"], cat_path=complete_laptop["categoryPath"], sq="HP EliteBook laptop", item=complete_laptop
    ) == "complete"

    incomplete_laptop = {
        "title": "HP ELITEBOOK 840 G5 Laptop w/ Intel Core i7-8650U 1.90 GHZ + 16 GB No HD No OS",
        "condition": "Used",
        "conditionId": "3000",
    }
    assert ItemValidator.classify_listing_scope(
        incomplete_laptop["title"], sq="HP EliteBook laptop", item=incomplete_laptop
    ) == "incomplete"

    parts_only_item = {
        "title": "HP EliteBook 840 G8 14 inch Laptop",
        "condition": "For parts or not working",
        "conditionId": "7000",
    }
    assert ItemValidator.classify_listing_scope(
        parts_only_item["title"], sq="HP EliteBook laptop", item=parts_only_item
    ) == "parts_only"

    component_item = {
        "title": "HP EliteBook 840 G5 Replacement Motherboard i7-8650U",
        "condition": "Used",
        "conditionId": "3000",
    }
    assert ItemValidator.classify_listing_scope(
        component_item["title"], sq="HP EliteBook laptop", item=component_item
    ) == "component"

    accessory_item = {
        "title": "65W Power Charger for HP EliteBook 840 G8",
        "condition": "New",
        "conditionId": "1000",
    }
    assert ItemValidator.classify_listing_scope(
        accessory_item["title"], sq="HP EliteBook laptop", item=accessory_item
    ) == "accessory"


def test_six_compulsory_conversational_intents():
    """Verify all 6 compulsory acceptance scenarios route to the intended conversational action."""
    state = {"product": "HP EliteBook laptop", "current_task_id": "task_hp_1"}

    # 1. Initial product request -> INTERVIEW (useful guidance)
    assert ConversationalOrchestrator.classify_conversational_action("I want an HP EliteBook", state) == "INTERVIEW"

    # 2. Budget + best model/specs -> BUYING_ADVICE
    assert ConversationalOrchestrator.classify_conversational_action(
        "My budget is $250; which model is best?", state
    ) == "BUYING_ADVICE"
    assert ConversationalOrchestrator.classify_conversational_action(
        "in $250 budget tell the best specification and model of laptop", state
    ) == "BUYING_ADVICE"

    # 3. Find available options -> SEARCH
    assert ConversationalOrchestrator.classify_conversational_action("Find available options", state) == "SEARCH"
    assert ConversationalOrchestrator.classify_conversational_action("Find the best available ones", state) == "SEARCH"

    # 4. Spec adequacy question -> BUYING_ADVICE (not automatic rejection)
    assert ConversationalOrchestrator.classify_conversational_action(
        "This one has 8GB RAM; is it good?", state
    ) == "BUYING_ADVICE"

    # 5. Find something better -> COMPARE
    assert ConversationalOrchestrator.classify_conversational_action("Find something better", state) == "COMPARE"

    # 6. Buy this one -> PURCHASE
    assert ConversationalOrchestrator.classify_conversational_action("Buy this one", state) == "PURCHASE"


@pytest.mark.asyncio
async def test_buying_advice_handler_uses_policy_and_updates_budget():
    """handle_buying_advice invokes LLM with BUYING_ADVISOR_POLICY, sets price_max, and never leaks Budget into aspects."""
    captured = {}

    async def _fake_generate(**kwargs):
        captured.update(kwargs)
        return LLMResponse(
            text=(
                "At a $250 maximum budget, targeting a refurbished HP EliteBook 840 G8 with an 11th Gen Core i5, "
                "16GB RAM, and at least a 256GB NVMe SSD gives strong everyday performance, with the 840 G7 as a solid backup. "
                "Would you like me to search live eBay listings for complete working units now?"
            ),
            provider="gemini",
            model="gemini-3.5-flash-lite",
            latency_ms=42.0,
        )

    active_state = {
        "current_task_id": "task_hp_2",
        "product": "HP EliteBook laptop",
        "aspect_filters": {"Budget": [250.0]},
    }
    with patch("backend.conversation.orchestrator.llm_gateway.generate", new=AsyncMock(side_effect=_fake_generate)):
        res = await ConversationalOrchestrator.handle_buying_advice(
            "My budget is $250; which model is best?",
            active_state,
        )

    assert BUYING_ADVISOR_POLICY in captured["system_prompt"]
    assert res["action"] == "buying_advice"
    assert res["consultation_mode"] == "BUYING_ADVICE"
    assert res["advice_provided"] is True
    assert active_state["price_max"] == 250.0
    assert "Budget" not in active_state["aspect_filters"]
    assert "840 G8" in res["speech_response"]


def test_purchase_confirmation_never_claims_order_placed():
    """'Buy this one' requires explicit confirmation and authorized checkout; never claims order placed."""
    active_state = {
        "current_task_id": "task_hp_3",
        "product": "HP EliteBook laptop",
        "items": [
            {
                "itemId": "v1|840g8|0",
                "title": "HP EliteBook 840 G8 Core i5 16GB RAM 256GB SSD",
                "price": {"value": "247.99", "currency": "USD"},
                "condition": "Very Good - Refurbished",
            }
        ],
    }
    res = ConversationalOrchestrator.handle_purchase_confirmation("Buy this one", active_state)
    assert res["action"] == "purchase_confirmation_required"
    assert res["order_placed"] is False
    assert res["checkout_authorized"] is False
    assert "not placed any order" in res["speech_response"].lower()
    assert "confirm" in res["speech_response"].lower()
