"""
Architectural Governance & Provenance Integrity Tests.
Verifies:
1. Budget is treated as a universal constraint with decoupled, non-mandatory question priority.
2. Evidence provenance guarantees that known_value does not automatically usurp USER_EXPLICIT.
3. Offline taxonomy data is explicitly tagged as simulated and never masquerades as live eBay authority.
4. Pre-specified budget ($300) sets question priority to NONE.
"""

import pytest
from artemis.ai.attribute_relevance import AttributeRelevanceEngine
from backend.conversation.adaptive_interview import (
    DiscoveredAttribute,
    EvidenceSource,
    AttributeProvenance,
    AttributeCategory,
    AttributeTier,
)
from backend.ebay.taxonomy_client import TaxonomyClient


def test_budget_relevance_and_question_priority_decoupling():
    """
    Budget is a universal customer requirement, but NOT an automatically mandatory Tier-1 question.
    When unspecified, question priority is MEDIUM (not CRITICAL), allowing initial search to proceed.
    """
    assessment = AttributeRelevanceEngine.assess_attribute(
        attribute_key="budget",
        product="laptop",
        known_specs={},
    )
    # Relevance is high as a filter constraint
    assert assessment.relevance_score >= 0.70
    # But question priority is NOT CRITICAL (does not block search or override functional specs)
    assert assessment.question_priority == "MEDIUM"
    assert assessment.customer_status == "UNANSWERED"


def test_budget_pre_specified_omits_question():
    """
    When customer specifies budget ('I have $300'), customer_status is SATISFIED
    and question priority is NONE, allowing focus on clarifying product type/domain.
    """
    assessment = AttributeRelevanceEngine.assess_attribute(
        attribute_key="budget",
        product="home appliance",
        known_specs={"budget": "300"},
    )
    assert assessment.customer_status == "SATISFIED"
    assert assessment.question_priority == "NONE"
    assert assessment.recommendation_status == "OMIT"


def test_evidence_provenance_known_value_does_not_usurp_listing_evidence():
    """
    A known value discovered from listing evidence or catalog data must preserve
    LISTING_EVIDENCE provenance and must NEVER be falsely attributed as USER_EXPLICIT.
    """
    listing_attr = DiscoveredAttribute(
        key="ram_size",
        label="RAM Size",
        tier=AttributeTier.ESSENTIAL,
        provenance=AttributeProvenance.ITEM_EVIDENCE,
        verified_by_taxonomy=True,
        reason="Observed across multiple seller listings",
        category=AttributeCategory.PRODUCT_FACT,
        known_value="16 GB",
    )
    # Crucial assertion: Having a known_value does NOT make it USER_EXPLICIT
    assert listing_attr.get_evidence_source() == EvidenceSource.LISTING_EVIDENCE
    assert listing_attr.get_evidence_source() != EvidenceSource.USER_EXPLICIT


def test_evidence_provenance_user_intent_is_correctly_user_explicit():
    """
    Attributes with USER_INTENT provenance are accurately attributed as USER_EXPLICIT.
    """
    user_attr = DiscoveredAttribute(
        key="use_case",
        label="Intended Use",
        tier=AttributeTier.HIGH_VALUE,
        provenance=AttributeProvenance.USER_INTENT,
        verified_by_taxonomy=False,
        reason="Stated directly by customer in query",
        category=AttributeCategory.BUYER_PREFERENCE,
        known_value="office work",
    )
    assert user_attr.get_evidence_source() == EvidenceSource.USER_EXPLICIT


def test_taxonomy_source_provenance_explicit_tagging():
    """
    Category suggestions explicitly tag source (live_ebay_api, taxonomy_cache, or simulated_offline_fallback),
    ensuring simulated test data is never mistaken for live marketplace taxonomy authority.
    """
    suggs = TaxonomyClient.get_category_suggestions_sync("centrifuge", include_offline_fallback=True)
    assert len(suggs) > 0
    top = suggs[0]
    assert "source" in top
    assert top["source"] in {"simulated_offline_fallback", "live_ebay_api", "taxonomy_cache"}
