"""Phase 6 Full Multi-Category Acceptance & Zero-Hardcoding E2E Suite."""

import json
import pytest

from artemis.gateway.pipeline import _build_consultative_interview_speech
from backend.conversation.adaptive_interview import (
    AdaptiveQuestionSelector,
    AttributeProvenance,
    AttributeTier,
    DiscoveredAttribute,
)
from backend.conversation.orchestrator import ConversationalOrchestrator
from backend.domain.recommendation_integrity import RecommendationIntegrityEngine
from backend.ebay.evidence_freshness import EvidenceFreshnessPolicy


@pytest.mark.parametrize(
    "product,category_id,aspect_name,options,chosen_val",
    [
        ("Espresso Grinder", "20673", "Grinding Method", ["Burr", "Blade", "Conical Burr"], ["Burr"]),
        ("Acoustic Guitar Case", "41409", "Case Type", ["Hardshell", "Gig Bag", "Soft Case"], ["Hardshell"]),
        ("Hydraulic Floor Jack", "179416", "Capacity", ["2 Ton", "3 Ton", "4 Ton"], ["3 Ton"]),
        ("Ceramic Planter", "159912", "Drainage", ["With Drainage Hole", "Self-Watering"], ["With Drainage Hole"]),
    ],
)
def test_zero_hardcoding_across_four_unseen_categories(product, category_id, aspect_name, options, chosen_val):
    # 1. Dynamic aspect speech grounding works without any hardcoded category rules
    active_state = {
        "product": product,
        "category_id": category_id,
        "price_max": 200,
        "intended_use": "home use",
        "pending_slot": {"field": "spec", "label": "spec", "aspect_name": aspect_name},
        "search_evidence": {
            "aspect_distributions": {aspect_name: {o: 100 for o in options}},
        },
    }
    speech = _build_consultative_interview_speech(active_state, fallback_question="Which option?")
    assert options[0] in speech
    assert aspect_name.lower() in speech.lower()

    # 2. Normalization never leaks Python list repr
    attr = DiscoveredAttribute(
        key="compatibility",
        label="Compatibility",
        tier=AttributeTier.HIGH_VALUE,
        provenance=AttributeProvenance.VERIFIED_TAXONOMY,
        verified_by_taxonomy=True,
        reason="dynamic aspect",
        taxonomy_aspect_name=aspect_name,
        options=options,
    )
    q = AdaptiveQuestionSelector._compose_question(
        {"product": product, "known": {"material": chosen_val}}, [attr]
    )
    assert "['" not in q
    assert "vehicle, or system" not in q.lower()

    # 3. Freshness fingerprint reacts dynamically to unseen aspect filters
    fp_base = EvidenceFreshnessPolicy.compute_fingerprint(product, category_id, {})
    fp_filtered = EvidenceFreshnessPolicy.compute_fingerprint(
        product, category_id, {"aspect_filters": {aspect_name: chosen_val}}
    )
    assert fp_base != fp_filtered

    # 4. Recommendation integrity verifies dynamic aspect with strict PASS/UNKNOWN/FAIL
    pass_item = {
        "itemId": "v1|p|0",
        "title": f"{product} {chosen_val[0]}",
        "price": {"value": "99.00"},
        "localizedAspects": [{"name": aspect_name, "value": chosen_val[0]}],
    }
    unknown_item = {
        "itemId": "v1|u|0",
        "title": f"{product} Standard",
        "price": {"value": "89.00"},
    }
    audit = RecommendationIntegrityEngine.audit_listings(
        [pass_item, unknown_item],
        {"price_max": 200, "aspect_filters": {aspect_name: chosen_val}},
    )
    assert audit["summary"]["pass_count"] == 1
    assert audit["summary"]["unknown_count"] == 1
    assert unknown_item["verification_status"] == "UNKNOWN"
