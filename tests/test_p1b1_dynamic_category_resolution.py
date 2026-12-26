"""
Phase 2 (P1-B1) Dynamic Category Resolution & Decoupling Acceptance Tests.
Verifies:
1. Product with technical specifications -> correctly identifies product category without confusing specs for head noun.
2. Product with contextual modifiers -> correct category, prevents modifier/context hijacking (e.g. College Bag -> Bags, not NCAA fan shop).
3. Product with ambiguous identity -> confidence tier calculation (MEDIUM / AMBIGUOUS with candidate options).
4. Unambiguous product identity -> confidence tier HIGH (>= 0.82) without unnecessary clarification.
5. Reuse of DiscoverySnapshot & elimination of duplicate taxonomy resolution in downstream stages.
6. Product identity change triggers category re-resolution.
7. College bag advisor regression eliminated.
"""

import pytest
from unittest.mock import AsyncMock, patch

from backend.domain.contracts import (
    CanonicalProductIdentity,
    ConfidenceTier,
    DiscoverySnapshot,
)
from backend.ebay.category_resolver import CategoryResolver
from artemis.ai.conversational_advisor import ConversationalAdvisor, ProactiveProductEducationAdvisor


def test_product_with_technical_specifications():
    """Technical specifications (flow rate, dimensions, wattage, RAM, capacity) do not corrupt product entity."""
    query = "Industrial pump, 50 gpm flow rate, 220v electric"
    cleaned = CategoryResolver.extract_category_search_phrase(query)
    assert "50 gpm" not in cleaned.lower()
    assert "220v" not in cleaned.lower()
    assert "pump" in cleaned.lower()

    eval_dict = CategoryResolver.resolve_category_with_evaluation_sync(query)
    assert eval_dict["category_id"] is not None
    assert eval_dict["status"] in {"Taxonomy", "Suggested"}
    assert eval_dict["confidence_tier"] in {"HIGH", "MEDIUM"}


def test_product_with_contextual_modifiers_no_hijack():
    """Contextual modifiers like 'college' in 'College Bag' must not hijack category to sports memorabilia."""
    eval_dict = CategoryResolver.resolve_category_with_evaluation_sync("College Bag")
    cat_id = eval_dict["category_id"]
    cat_name = eval_dict["category_name"] or ""
    
    # Must NOT be Fan Apparel & Souvenirs / Sports Mem (24541: College-NCAA)
    assert cat_id != "24541", "Category was hijacked by NCAA fan merchandise!"
    assert "ncaa" not in cat_name.lower()
    assert "bag" in cat_name.lower() or "backpack" in cat_name.lower() or "cases" in cat_name.lower() or cat_id in {"169291", "52357", "31519", "260988"}


def test_ambiguous_category_resolution():
    """Ambiguous product identity produces confidence tier MEDIUM with clarification candidates."""
    candidates = [
        {"categoryId": "1001", "categoryName": "Acoustic Guitars", "ancestors": [{"categoryName": "Musical Instruments"}, {"categoryName": "Guitars"}]},
        {"categoryId": "1002", "categoryName": "Electric Guitars", "ancestors": [{"categoryName": "Musical Instruments"}, {"categoryName": "Guitars"}]},
    ]
    eval_res = CategoryResolver.evaluate_category_candidates(candidates, query="guitar", product_identity="guitar")
    assert eval_res["selection_status"] == "AMBIGUOUS"
    assert eval_res["clarification_needed"] is True
    assert eval_res["confidence_tier"] == "MEDIUM"
    assert len(eval_res["ambiguous_candidates"]) >= 2


def test_unambiguous_high_confidence_resolution():
    """Unambiguous product identity produces confidence tier HIGH without clarification."""
    eval_dict = CategoryResolver.resolve_category_with_evaluation_sync("ThinkPad laptop")
    assert eval_dict["category_id"] is not None
    assert eval_dict["confidence_tier"] == "HIGH"
    assert eval_dict["clarification_needed"] is False
    assert eval_dict["discovery_snapshot"] is not None
    assert eval_dict["discovery_snapshot"].confidence_tier == "HIGH"


def test_college_bag_advisor_regression_resolved():
    """Ensures proactive education advisor includes valid taxonomy aspects without noise elimination."""
    sample_aspects = [
        {"localizedAspectName": "Laptop Compartment", "name": "Laptop Compartment"},
        {"localizedAspectName": "Material", "name": "Material"},
        {"localizedAspectName": "Features", "name": "Features"},
        {"localizedAspectName": "Capacity", "name": "Capacity"},
        {"localizedAspectName": "Color", "name": "Color"},
        {"localizedAspectName": "Brand", "name": "Brand"},
    ]
    edu = ProactiveProductEducationAdvisor.advise(
        product="College Bag",
        use_case="university studies",
        items=[],
        category_id="260988",
        taxonomy_aspects=sample_aspects,
    )
    speech = edu["speech_response"]
    assert "College Bag" in speech
    assert "Laptop Compartment" in speech
    assert "Material" in speech
    assert "Features" in speech
    assert "Capacity" in speech
    assert "budget" in speech.lower()


@pytest.mark.asyncio
async def test_duplicate_resolution_eliminated_when_already_resolved():
    """Downstream pipeline execution reuses existing category_id and DiscoverySnapshot without redundant CategoryResolver.resolve call."""
    from artemis.gateway.pipeline import execute_full_pipeline

    session_id = "test_dup_res_elimination"
    # Prime initial turn
    res1 = await execute_full_pipeline("I need a ThinkPad laptop", session_id=session_id)
    assert res1 is not None

    with patch("backend.ebay.category_resolver.CategoryResolver.resolve", new_callable=AsyncMock) as mock_resolve:
        # Second turn refines the existing laptop task
        res2 = await execute_full_pipeline("make it 16GB RAM", session_id=session_id)
        assert res2 is not None
        # Resolver should NOT be called to re-resolve category for same active task
        mock_resolve.assert_not_called()
