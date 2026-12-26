"""End-to-End Acceptance Test: ARTEMIS Phase — Complete Alexa-Style Buyer Experience.

Tests the full 6-step conversational shopping journey without losing context or
inventing product facts:
1. "I need an HP laptop under $250 for office work." -> clean budget + use-case + buying advice
2. "Find available options" -> real eBay-format listing validation (filters parts-only/incomplete,
   keeps complete laptops mentioning CPU/RAM, evaluates budget against price, never rejects on soft prefs)
3. "Compare the top 3 options" -> evidence-grounded top-3 comparison with honest unverified disclosure
4. "This one has 8GB RAM; is it good?" -> contextual advisory answer without rejection or context loss
5. "Find something better" -> compares existing cached results first without unnecessary search
6. "Buy the first one" -> resolves item #1, gated purchase confirmation + honest eBay listing handoff
   (never claims auto-payment, completed order, or live eBay Cart sync)
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from artemis.ai.constraint_parser import ConstraintParser
from artemis.ebay.validator import ItemValidator
from backend.ai.llm_gateway import LLMResponse
from backend.conversation.orchestrator import ConversationalOrchestrator
from backend.domain.recommendation_integrity import RecommendationIntegrityEngine
from backend.ebay.cart_client import CartClient


SAMPLE_EBAY_LISTINGS = [
    {
        "itemId": "v1|840g8-001|0",
        "title": "HP EliteBook 840 G8 14\" FHD Core i5-1145G7 16GB RAM 256GB NVMe SSD Win 11 Pro",
        "price": {"value": "247.99", "currency": "USD"},
        "condition": "Very Good - Refurbished",
        "conditionId": "2020",
        "categoryPath": "Computers/Tablets & Networking|Laptops & Netbooks|PC Laptops & Netbooks",
        "seller": {"feedbackPercentage": "99.4", "feedbackScore": 4820},
        "itemWebUrl": "https://www.ebay.com/itm/840g8-001",
        "localizedAspects": [
            {"name": "Brand", "value": "HP"},
            {"name": "RAM Size", "value": "16 GB"},
            {"name": "SSD Capacity", "value": "256 GB"},
        ],
    },
    {
        "itemId": "v1|840g7-002|0",
        "title": "HP EliteBook 840 G7 14\" FHD Intel Core i5-10310U 16GB RAM 256GB SSD Windows 11",
        "price": {"value": "199.00", "currency": "USD"},
        "condition": "Good - Refurbished",
        "conditionId": "2030",
        "categoryPath": "Computers/Tablets & Networking|Laptops & Netbooks|PC Laptops & Netbooks",
        "seller": {"feedbackPercentage": "98.9", "feedbackScore": 2150},
        "itemWebUrl": "https://www.ebay.com/itm/840g7-002",
        "localizedAspects": [
            {"name": "Brand", "value": "HP"},
            {"name": "RAM Size", "value": "16 GB"},
            {"name": "SSD Capacity", "value": "256 GB"},
        ],
    },
    {
        "itemId": "v1|840g5-003|0",
        "title": "HP ELITEBOOK 840 G5 Laptop w/ Intel Core i7-8650U 1.90 GHz + 16GB RAM 256GB SSD",
        "price": {"value": "224.50", "currency": "USD"},
        "condition": "Used",
        "conditionId": "3000",
        "categoryPath": "Computers/Tablets & Networking|Laptops & Netbooks|PC Laptops & Netbooks",
        "seller": {"feedbackPercentage": "99.1", "feedbackScore": 910},
        "itemWebUrl": "https://www.ebay.com/itm/840g5-003",
        "localizedAspects": [
            {"name": "Brand", "value": "HP"},
            {"name": "RAM Size", "value": "16 GB"},
            {"name": "SSD Capacity", "value": "256 GB"},
        ],
    },
    # Should be filtered out as incomplete (missing HDD/OS)
    {
        "itemId": "v1|840g5-incomplete|0",
        "title": "HP ELITEBOOK 840 G5 Laptop w/ Intel Core i7-8650U 1.90 GHZ + 16 GB No HD No OS",
        "price": {"value": "165.00", "currency": "USD"},
        "condition": "Used",
        "conditionId": "3000",
        "itemWebUrl": "https://www.ebay.com/itm/840g5-incomplete",
    },
    # Should be filtered out as parts-only (eBay conditionId 7000)
    {
        "itemId": "v1|840g8-parts|0",
        "title": "HP EliteBook 840 G8 14 inch Laptop Core i5",
        "price": {"value": "120.00", "currency": "USD"},
        "condition": "For parts or not working",
        "conditionId": "7000",
        "itemWebUrl": "https://www.ebay.com/itm/840g8-parts",
    },
]


@pytest.mark.asyncio
async def test_complete_alexa_style_buyer_experience_e2e():
    """Full 6-step Alexa-style buyer journey with strict context preservation & honest handoff."""
    # Step 1: User states product + budget + use case
    turn1 = "I need an HP laptop under $250 for office work."
    parsed = ConstraintParser._deterministic_fallback(turn1)
    assert parsed["price_max"] == 250.0
    assert parsed["use_case"] == "office work"
    assert "Budget" not in (parsed.get("aspect_filters") or {})

    active_state = {
        "current_task_id": "task_alexa_e2e_1",
        "product": "HP EliteBook laptop",
        "search_query": "HP EliteBook laptop",
        "price_max": parsed["price_max"],
        "currency": "USD",
        "use_case": parsed["use_case"],
        "brand": "HP",
        "aspect_filters": {},
        "soft_preferences": {"SSD Capacity": ["512 GB"], "Battery Health": ["80%+"]},
    }

    async def _mock_advice(**kwargs):
        return LLMResponse(
            text=(
                "For office work under $250, targeting a refurbished HP EliteBook 840 G8 with an 11th Gen Core i5, "
                "16GB RAM, and at least a 256GB SSD is ideal, with the 840 G7 as a strong value backup. "
                "Would you like me to search live eBay listings now?"
            ),
            provider="gemini",
            model="gemini-3.5-flash-lite",
            latency_ms=35.0,
        )

    with patch("backend.conversation.orchestrator.llm_gateway.generate", new=AsyncMock(side_effect=_mock_advice)):
        advice_res = await ConversationalOrchestrator.handle_buying_advice(
            "My budget is $250; which model and specs are best for office work?",
            active_state,
        )
    assert advice_res["action"] == "buying_advice"
    assert active_state["price_max"] == 250.0

    # Step 2: Explicit search -> filter & audit real-format listings
    assert ConversationalOrchestrator.classify_conversational_action("Find available options", active_state) == "SEARCH"

    eligible = []
    rejected_ids = []
    for it in SAMPLE_EBAY_LISTINGS:
        scope = ItemValidator.classify_listing_scope(
            it["title"], cat_path=it.get("categoryPath", ""), sq=active_state["search_query"], item=it
        )
        if scope != "complete":
            rejected_ids.append(it["itemId"])
            continue
        audit = RecommendationIntegrityEngine.verify_listing(it, active_state)
        assert audit["budget_status"] == "PASS"
        assert audit["verdict"] == "PASS"  # Soft preferences (512GB SSD / Battery Health) must NOT reject
        eligible.append(it)

    assert len(eligible) == 3
    assert "v1|840g5-incomplete|0" in rejected_ids
    assert "v1|840g8-parts|0" in rejected_ids
    active_state["items"] = eligible

    # Step 3: Compare top 3 options (evidence-grounded, zero hallucination)
    assert ConversationalOrchestrator.classify_conversational_action("Compare the top 3 options", active_state) == "COMPARE"
    with patch("backend.conversation.orchestrator.llm_gateway.generate", new=AsyncMock(return_value=None)):
        cmp_res = await ConversationalOrchestrator.handle_compare_or_better("Compare the top 3 options", active_state)
    assert cmp_res["action"] == "compare"
    assert cmp_res["needs_new_search"] is False
    assert len(cmp_res["compared_items"]) == 3
    assert "247.99" in cmp_res["speech_response"]
    assert "199.00" in cmp_res["speech_response"]
    assert "unconfirmed" in cmp_res["speech_response"].lower()

    # Step 4: Follow-up Q&A without losing context or rejecting
    q4 = "This one has 8GB RAM; is it good?"
    assert ConversationalOrchestrator.classify_conversational_action(q4, active_state) == "BUYING_ADVICE"
    with patch("backend.conversation.orchestrator.llm_gateway.generate", new=AsyncMock(side_effect=_mock_advice)):
        q4_res = await ConversationalOrchestrator.handle_buying_advice(q4, active_state)
    assert q4_res["action"] == "buying_advice"
    assert active_state["current_task_id"] == "task_alexa_e2e_1"
    assert len(active_state["items"]) == 3

    # Step 5: "Find something better" compares cached options first
    assert ConversationalOrchestrator.classify_conversational_action("Find something better", active_state) == "COMPARE"
    with patch("backend.conversation.orchestrator.llm_gateway.generate", new=AsyncMock(return_value=None)):
        better_res = await ConversationalOrchestrator.handle_compare_or_better("Find something better", active_state)
    assert better_res["needs_new_search"] is False

    # Step 6: "Buy the first one" -> gated confirmation + honest eBay listing handoff
    assert ConversationalOrchestrator.classify_conversational_action("Buy the first one", active_state) == "PURCHASE"
    purch_res = ConversationalOrchestrator.handle_purchase_confirmation("Buy the first one", active_state)
    assert purch_res["action"] == "purchase_confirmation_required"
    assert purch_res["order_placed"] is False
    assert purch_res["checkout_authorized"] is False
    assert purch_res["ebay_cart_synced"] is False
    assert purch_res["handoff_mode"] == "ebay_listing_handoff"
    assert purch_res["selected_item"]["itemId"] == "v1|840g8-001|0"
    assert purch_res["handoff_url"] == "https://www.ebay.com/itm/840g8-001"
    assert "not placed any order" in purch_res["speech_response"].lower()

    # Confirm CartClient honestly declares eBay Browse Shopping Cart API unsupported
    cart_res = await CartClient.add_item("v1|840g8-001|0", 1)
    assert cart_res["supported"] is False
    assert cart_res["ebay_cart_synced"] is False
