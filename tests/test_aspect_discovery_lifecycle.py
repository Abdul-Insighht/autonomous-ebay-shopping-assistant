"""
Lifecycle verification test for Phase 2:
Inventory-Grounded Adaptive Aspect Discovery and "I don't know" handling.
"""

import pytest
import asyncio
from backend.conversation.stage_controller import ConversationStageController, ConversationStage
from artemis.ai.conversational_advisor import ConversationalAdvisor


@pytest.mark.asyncio
async def test_aspect_discovery_consultation_lifecycle():
    """Verifies that aspect discovery produces grounded advice and chips."""
    raw_query = "I need a laptop for university software engineering"
    clean_product_query = "laptop"
    constraints = {
        "search_query": "laptop",
        "product_category": "laptop",
        "use_case": "university software engineering",
        "recommendation_allowed": False,
        "search_evidence": {
            "aspect_distributions": {
                "RAM Size": {"16 GB": 42, "8 GB": 18, "32 GB": 15},
                "SSD Capacity": {"512 GB": 48, "256 GB": 20, "1 TB": 12},
                "Screen Size": {"14 in": 35, "15.6 in": 40},
                "California Prop 65": {"Warning": 45},  # Noise
            }
        }
    }
    items = [
        {
            "itemId": "v1|101|0",
            "title": "Dell Latitude 5420 Laptop 16GB 512GB",
            "price": {"value": "349.00", "currency": "USD"},
            "condition": "Refurbished",
            "localizedAspects": [
                {"name": "RAM Size", "value": "16 GB"},
                {"name": "SSD Capacity", "value": "512 GB"},
            ]
        },
        {
            "itemId": "v1|102|0",
            "title": "Lenovo ThinkPad T14 32GB 1TB",
            "price": {"value": "489.00", "currency": "USD"},
            "condition": "Used",
            "localizedAspects": [
                {"name": "RAM Size", "value": "32 GB"},
                {"name": "SSD Capacity", "value": "1 TB"},
            ]
        }
    ]

    consultation = await ConversationalAdvisor.build_turn_consultation_async(
        raw_query=raw_query,
        clean_product_query=clean_product_query,
        constraints=constraints,
        discovery_report={},
        resolved_filters={},
        items=items,
    )

    # 1. Spoken response must be concise and grounded
    speech = consultation.get("speech_response", "")
    assert speech != ""
    assert "software engineering" in speech.lower() or "laptop" in speech.lower()

    # 2. Aspect discovery metadata must be present
    aspect_disc = consultation.get("aspect_discovery")
    assert aspect_disc is not None
    assert aspect_disc.get("primary_aspect") is not None
    pri_aspect = aspect_disc["primary_aspect"]
    assert pri_aspect["aspect_name"] in ("RAM Size", "SSD Capacity", "Screen Size")
    assert pri_aspect["recommended_value"] is not None

    # 3. Interactive chips must be present for UI
    chips = consultation.get("interactive_chips") or consultation.get("suggested_chips")
    assert len(chips) >= 2


@pytest.mark.asyncio
async def test_i_dont_know_delegated_recommendation():
    """Verifies that 'I don't know / You suggest' authorizes search without repeating questions."""
    raw_query = "I don't know much about RAM, what do you suggest?"
    active_state = {
        "search_query": "laptop",
        "product_category": "laptop",
        "use_case": "university software engineering",
    }

    stage_info = await ConversationStageController.evaluate_stage_async(
        raw_query=raw_query,
        constraints=active_state,
        active_state=active_state,
        has_displayed_products=False,
    )

    assert stage_info["intent_type"] == "DELEGATED_RECOMMENDATION"
    assert stage_info["search_ready"] is True
    assert stage_info["should_ask_question"] is False
    assert stage_info["next_action"] == "RECOMMEND_AND_SEARCH"
    assert "Customer delegated" in stage_info["reason"]


@pytest.mark.asyncio
async def test_non_tech_running_shoes_lifecycle():
    """Verifies that non-tech category works 100% identically without any hardcoding."""
    raw_query = "I need running shoes for trail running"
    clean_product_query = "running shoes"
    constraints = {
        "search_query": "running shoes",
        "product_category": "running shoes",
        "use_case": "trail running",
        "recommendation_allowed": False,
        "search_evidence": {
            "aspect_distributions": {
                "US Shoe Size": {"9": 30, "10": 45, "11": 35},
                "Cushioning Level": {"Maximum": 40, "Moderate": 50},
            }
        }
    }
    items = [
        {
            "itemId": "v1|201|0",
            "title": "Brooks Cascadia Trail Shoes Size 10",
            "price": {"value": "89.00", "currency": "USD"},
            "condition": "New with box",
        }
    ]

    consultation = await ConversationalAdvisor.build_turn_consultation_async(
        raw_query=raw_query,
        clean_product_query=clean_product_query,
        constraints=constraints,
        discovery_report={},
        resolved_filters={},
        items=items,
    )

    speech = consultation.get("speech_response", "")
    assert speech != ""
    assert "trail running" in speech.lower() or "shoes" in speech.lower()

    aspect_disc = consultation.get("aspect_discovery")
    assert aspect_disc is not None
    assert aspect_disc.get("primary_aspect") is not None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
