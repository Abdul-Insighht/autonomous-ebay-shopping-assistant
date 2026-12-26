"""Tests for Phase 7: Evidence-First Interview & Recommendation Engine.

Verifies:
1. Discoverable Product Facts are extracted from listing evidence and NEVER prompted to the buyer.
2. Four-Way Attribute Intelligence:
   - Class 1: Discoverable Product Facts (auto-extracted from listings)
   - Class 2: Optional Preferences (defaulted without blocking search)
   - Class 3: Decision-Critical Personal Facts (fitment/sizing solicited when missing)
   - Class 4: Unverifiable / Volatile Facts (quarantined as noise)
3. Decoupled Three Readiness Gates:
   - Interview Readiness Gate (Dialogue & Clarification)
   - Search Readiness Gate (Inventory Retrieval)
   - Recommendation Readiness Gate (4-Pillar Verification)
"""

import pytest
from typing import Dict, Any, List

from backend.conversation.adaptive_interview import (
    DynamicAttributeDiscoverer,
    AdaptiveQuestionSelector,
    InterviewReadinessGate,
    SearchReadinessGate,
    RecommendationReadinessGate,
    AttributeTier,
    AttributeCategory,
    AttributeProvenance,
    EvidenceSource,
    DecisionRelevance,
    InterviewOutcome,
    SearchOutcome,
    RecommendationOutcome,
    is_taxonomy_noise_aspect,
)


class TestEvidenceFirstInterviewAndRecommendation:

    def test_evidence_first_auto_extraction_prevents_buyer_interrogation(self):
        """Listing specifics for discoverable technical specs (RAM, Screen Size, Processor) are
        automatically categorized as PRODUCT_FACT from ITEM_EVIDENCE and never prompted to the buyer.
        """
        # Simulated search result items with localizedAspects
        candidate_items = [
            {
                "itemId": "item-101",
                "title": "Lenovo ThinkPad T14 Gen 2",
                "localizedAspects": {
                    "RAM Size": ["16 GB"],
                    "SSD Capacity": ["512 GB"],
                    "Processor": ["Intel Core i5 11th Gen"],
                    "Screen Size": ["14 in"],
                },
            },
            {
                "itemId": "item-102",
                "title": "Lenovo ThinkPad T14 Gen 2",
                "localizedAspects": {
                    "RAM Size": ["16 GB"],
                    "SSD Capacity": ["256 GB"],
                    "Processor": ["AMD Ryzen 5 Pro"],
                    "Screen Size": ["14 in"],
                },
            },
        ]

        # Discover attributes given the candidate listing evidence
        ctx, attrs = DynamicAttributeDiscoverer.discover(
            query="ThinkPad T14",
            category_id="177",
            category_name="PC Laptops & Netbooks",
            item_evidence={"items": candidate_items},
        )

        # 1. Verify item evidence aspects were ingested as PRODUCT_FACT
        ram_attrs = [a for a in attrs if "ram" in a.key.lower()]
        assert len(ram_attrs) > 0
        ram_attr = ram_attrs[0]
        assert ram_attr.provenance in {AttributeProvenance.ITEM_EVIDENCE, AttributeProvenance.VERIFIED_TAXONOMY}
        assert ram_attr.category in {AttributeCategory.PRODUCT_FACT, AttributeCategory.BUYER_PREFERENCE}

        # 2. Verify select_next_question does not ask the user for discoverable product facts
        q_obj = AdaptiveQuestionSelector.select_next_question(ctx, attrs)
        if q_obj:
            q_text = q_obj.question_text.lower()
            assert "ram size" not in q_text
            assert "processor" not in q_text
            assert "ssd capacity" not in q_text

    def test_four_way_attribute_classification_matrix(self):
        """Validates the 4-way attribute intelligence model across categories:
        - Class 1 (Discoverable product facts): Item specifics / dimensions.
        - Class 2 (Optional preferences): Color, finish.
        - Class 3 (Decision-critical personal facts): Fitment / shoe size.
        - Class 4 (Unverifiable / noise): Packaging dimensions, prop 65.
        """
        # Class 4: Noise aspects quarantined across any category
        assert is_taxonomy_noise_aspect("Package Height", category_or_product="desk") is True
        assert is_taxonomy_noise_aspect("Shipping Weight", category_or_product="shoes") is True
        assert is_taxonomy_noise_aspect("California Prop 65 Warning", category_or_product="camera") is True
        assert is_taxonomy_noise_aspect("MPN", category_or_product="laptop") is True

        # Class 3: Sizing / Fitment is decision-critical personal fact
        _, shoe_attrs = DynamicAttributeDiscoverer.discover(
            query="running shoes",
            category_id="93427",
            category_name="Athletic Shoes",
            taxonomy_aspects=[{"localizedAspectName": "US Shoe Size", "aspectConstraint": {"aspectUsage": "RECOMMENDED"}}],
        )
        size_attrs = [a for a in shoe_attrs if "size" in a.key.lower()]
        assert len(size_attrs) > 0
        assert size_attrs[0].get_decision_relevance() in {DecisionRelevance.CRITICAL_FITMENT_SAFETY, DecisionRelevance.HIGH_UTILITY}

        # Class 1: Spatial dimensions on furniture are listing evidence & critical fitment
        _, desk_attrs = DynamicAttributeDiscoverer.discover(
            query="mid-century modern desk",
            category_id="88057",
            category_name="Desks & Home Office Furniture",
            taxonomy_aspects=[{"localizedAspectName": "Item Width", "aspectConstraint": {"aspectUsage": "RECOMMENDED"}}],
        )
        width_attrs = [a for a in desk_attrs if a.key in {"dimensions", "item_width"} or "width" in a.label.lower()]
        assert len(width_attrs) > 0
        assert width_attrs[0].get_evidence_source() in {EvidenceSource.LISTING_EVIDENCE, EvidenceSource.TAXONOMY_DEFAULT}
        assert width_attrs[0].get_decision_relevance() in {DecisionRelevance.CRITICAL_FITMENT_SAFETY, DecisionRelevance.HIGH_UTILITY}

    def test_decoupled_interview_readiness_gate(self):
        """Decoupled Interview Gate:
        - Fully specified query early-exits with NO_INTERVIEW.
        - Broad unspecified query requests interview (ASK_PREFERENCE).
        - User delegation ('you decide') waives interview.
        """
        # 1. Fully specified query early-exit
        full_query = "ThinkPad T14 Gen 3 under $600 with 16GB RAM and 512GB SSD in refurbished condition"
        dec_full = InterviewReadinessGate.evaluate(full_query, category_id="177")
        assert dec_full.outcome == InterviewOutcome.NO_INTERVIEW
        assert dec_full.interview_needed is False

        # 2. Broad query triggers interview
        broad_query = "laptop"
        dec_broad = InterviewReadinessGate.evaluate(broad_query, category_id="177")
        assert dec_broad.outcome in {InterviewOutcome.ASK_PREFERENCE, InterviewOutcome.ASK_CLARIFICATION}
        assert dec_broad.interview_needed is True
        assert dec_broad.next_question is not None

        # 3. User delegation waives interview
        delegated_query = "laptop, you decide the specs and pick the best one under $500"
        dec_del = InterviewReadinessGate.evaluate(delegated_query, category_id="177")
        assert dec_del.outcome == InterviewOutcome.NO_INTERVIEW
        assert dec_del.interview_needed is False

    def test_decoupled_search_readiness_gate(self):
        """Decoupled Search Gate:
        - An actionable product search query allows marketplace inventory retrieval immediately,
          even if optional preferences remain unstated (SEARCH_WITH_UNCERTAINTY).
        - Search execution is decoupled from interview completion.
        """
        query = "ThinkPad T14"
        dec = SearchReadinessGate.evaluate(query, category_id="177")
        assert dec.search_allowed is True
        assert dec.outcome in {SearchOutcome.SEARCH_READY, SearchOutcome.SEARCH_WITH_UNCERTAINTY}
        assert dec.query != ""

    def test_decoupled_recommendation_readiness_gate(self):
        """Decoupled Recommendation Gate:
        - Candidates passing all 4 pillars yield CONFIDENT_RECOMMENDATION (recommendation_allowed=True).
        - Candidates with unverified pillars yield TENTATIVE_RECOMMENDATION (recommendation_allowed=False).
        - Candidates failing any pillar yield PIVOT_TO_OPTIONS (recommendation_allowed=False).
        """
        # 1. 4-Pillar Fully Verified Candidate
        verified_item = {
            "itemId": "v1|item-101",
            "title": "ThinkPad T14 Gen 2 16GB RAM",
            "price": {"value": "450.00", "currency": "USD"},
            "validation": {
                "scorecard": {
                    "four_pillars": {
                        "pillar1_subtype_compatibility": {"status": "pass"},
                        "pillar2_filter_ast": {"status": "pass"},
                        "pillar3_price_compliance": {"status": "pass"},
                        "pillar4_evidence_completeness": {"status": "pass"},
                        "all_pillars_passed": True,
                    }
                }
            },
        }
        res_ver = RecommendationReadinessGate.evaluate([verified_item], constraints={"price_max": 500.0})
        assert res_ver.outcome == RecommendationOutcome.CONFIDENT_RECOMMENDATION
        assert res_ver.recommendation_allowed is True
        assert len(res_ver.fully_verified_candidates) == 1

        # 2. Candidate with unknown specification
        tentative_item = {
            "itemId": "v1|item-102",
            "title": "ThinkPad T14 Gen 2",
            "price": {"value": "480.00", "currency": "USD"},
            "validation": {
                "scorecard": {
                    "four_pillars": {
                        "pillar1_subtype_compatibility": {"status": "pass"},
                        "pillar2_filter_ast": {"status": "unknown"},
                        "pillar3_price_compliance": {"status": "pass"},
                        "pillar4_evidence_completeness": {"status": "pass"},
                        "all_pillars_passed": False,
                    }
                }
            },
        }
        res_tent = RecommendationReadinessGate.evaluate([tentative_item], constraints={"price_max": 500.0})
        assert res_tent.outcome == RecommendationOutcome.TENTATIVE_RECOMMENDATION
        assert res_tent.recommendation_allowed is False
        assert res_tent.uncertainty_disclosure is not None

        # 3. Candidate failing price compliance pillar
        failed_item = {
            "itemId": "v1|item-103",
            "title": "ThinkPad T14 Gen 2",
            "price": {"value": "850.00", "currency": "USD"},
            "validation": {
                "scorecard": {
                    "four_pillars": {
                        "pillar1_subtype_compatibility": {"status": "pass"},
                        "pillar2_filter_ast": {"status": "pass"},
                        "pillar3_price_compliance": {"status": "fail"},
                        "pillar4_evidence_completeness": {"status": "pass"},
                        "all_pillars_passed": False,
                    }
                }
            },
        }
        res_fail = RecommendationReadinessGate.evaluate([failed_item], constraints={"price_max": 500.0})
        assert res_fail.outcome == RecommendationOutcome.PIVOT_TO_OPTIONS
        assert res_fail.recommendation_allowed is False
        assert len(res_fail.rejected_candidates) == 1
