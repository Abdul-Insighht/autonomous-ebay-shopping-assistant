"""Comprehensive regression tests for DB/Redis-first two-way conversational assistant & P0 fixes."""
from __future__ import annotations

import asyncio
import pytest


def test_validator_accepts_numeric_condition_ids():
    from artemis.ebay.validator import ItemValidator

    item = {
        "itemId": "v1|123|0",
        "title": "Breville Barista Express Espresso Machine",
        "condition": "New",
        "conditionId": "1000",
        "price": {"value": "599.99", "currency": "USD"},
    }
    passed, reasons, scorecard = ItemValidator.validate_item(item, {"conditions": ["1000"]})
    assert passed is True, f"Expected numeric conditionId '1000' to pass, got reasons={reasons}"
    assert scorecard["condition_passed"] is True

    passed_bad, reasons_bad, _ = ItemValidator.validate_item(item, {"conditions": ["3000"]})
    assert passed_bad is False
    assert any("Condition ID 1000" in r for r in reasons_bad)


def test_validator_unit_separation_and_multi_measurement_title():
    from artemis.ebay.validator import ItemValidator

    # Mass vs Data & Length vs Data & Voltage vs Power
    assert ItemValidator._parse_dimensional_value("500 g")[0] == "mass"
    assert ItemValidator._parse_dimensional_value("2 m")[0] == "length"
    assert ItemValidator._parse_dimensional_value("512 GB")[0] == "data"
    assert ItemValidator._parse_dimensional_value("12V")[0] == "voltage"
    assert ItemValidator._parse_dimensional_value("12W")[0] == "power"
    assert ItemValidator._parse_dimensional_value("12A")[0] == "current"

    # Multi-measurement title: 16GB RAM comes before 512GB SSD
    status = ItemValidator.validate_attribute(
        None,
        "512GB",
        "SSD Capacity",
        item_title="Business Laptop 16GB RAM 512GB SSD Windows 11",
    )
    assert status == "PASS"


def test_validator_audit_attaches_validation_on_input_items():
    from artemis.ebay.validator import ItemValidator

    items = [
        {"itemId": "1", "title": "Widget", "conditionId": "3000", "price": {"value": "50", "currency": "USD"}},
    ]
    buckets = ItemValidator.audit_and_classify(items, {"conditions": ["1000"]})
    assert len(buckets["rejected"]) == 1
    assert items[0].get("validation", {}).get("passed") is False


def test_ranker_recognizes_eligible_verdict():
    from artemis.ebay.ranker import ItemRanker

    item = {
        "itemId": "v1|999|0",
        "title": "Breville Bambino Espresso Machine",
        "price": {"value": "299.00", "currency": "USD"},
        "condition": "New",
        "conditionId": "1000",
        "seller": {"feedbackPercentage": "99.5", "feedbackScore": 2000},
    }
    factors = ItemRanker.evaluate_ranking_factors(
        item,
        {"search_query": "espresso machine"},
        compat={"verdict": "ELIGIBLE", "compatibility_score": 1.0, "reasons": [], "passed": True},
    )
    assert any("Matches requested product subtype" in r for r in factors["why_ranked"])


def test_supermemory_no_non_matching_fallback_and_filter_removal_invalidates_cache():
    from artemis.memory.supermemory import supermemory

    old_key = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "conditions": ["new"],
        "brand": "breville",
        "price_max": 500,
    })
    # Removing condition filter widens results -> MUST NOT reuse New-only cache
    new_key_removed_cond = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "conditions": [],
        "brand": "breville",
        "price_max": 500,
    })
    assert supermemory.is_valid_narrowing(old_key, new_key_removed_cond) is False

    # Removing brand widens results -> MUST NOT reuse Breville-only cache
    new_key_removed_brand = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "conditions": ["new"],
        "price_max": 500,
    })
    assert supermemory.is_valid_narrowing(old_key, new_key_removed_brand) is False

    # Tightening price while keeping condition & brand -> valid narrowing
    new_key_narrower = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "conditions": ["new"],
        "brand": "breville",
        "price_max": 400,
    })
    assert supermemory.is_valid_narrowing(old_key, new_key_narrower) is True


def test_evidence_sufficiency_ignores_pipeline_metadata_keys():
    from backend.conversation.evidence_sufficiency import EvidenceSufficiencyChecker

    mandatory = EvidenceSufficiencyChecker._mandatory_fields({
        "price_max": 500,
        "llm_context": {"summary": "hello"},
        "catalog_intelligence": {"source": "db"},
        "screen_items": [],
        "top_item": {"itemId": "1"},
        "canonical_turn": {"turn_id": "t1"},
    })
    assert mandatory == {"price_max"}


def test_constraint_parser_preserves_pro_max_and_declarative_preserves_ac_adapter():
    from artemis.ai.constraint_parser import ConstraintParser
    from backend.filters.declarative_engine import DeclarativeFilterEngine

    det = ConstraintParser._deterministic_fallback("iPhone 15 Pro Max under $900")
    assert "max" in det["search_query"].lower()
    assert det["price_max"] == 900.0

    cleaned = DeclarativeFilterEngine.clean_product_query("AC adapter for laptop")
    assert "air conditioner" not in cleaned.lower()


def test_catalog_intelligence_and_universal_db_grounded_advisor():
    from backend.ebay.catalog_intelligence import CatalogIntelligenceService
    from artemis.ai.conversational_advisor import ProactiveProductEducationAdvisor

    sample_items = [
        {
            "itemId": "e1",
            "title": "Breville Barista Express Semi-Automatic Espresso Machine",
            "price": {"value": "549.00", "currency": "USD"},
            "condition": "New",
            "localizedAspects": [
                {"name": "Brand", "value": "Breville"},
                {"name": "Type", "value": "Semi-Automatic"},
                {"name": "Bar Pressure", "value": "15 bar"},
            ],
        },
        {
            "itemId": "e2",
            "title": "De'Longhi Dedica Espresso Machine",
            "price": {"value": "249.00", "currency": "USD"},
            "condition": "Refurbished",
            "localizedAspects": [
                {"name": "Brand", "value": "De'Longhi"},
                {"name": "Type", "value": "Semi-Automatic"},
                {"name": "Bar Pressure", "value": "15 bar"},
            ],
        },
        {
            "itemId": "e3",
            "title": "Jura E8 Super-Automatic Espresso Machine",
            "price": {"value": "1299.00", "currency": "USD"},
            "condition": "Used",
            "localizedAspects": [
                {"name": "Brand", "value": "Jura"},
                {"name": "Type", "value": "Super-Automatic"},
                {"name": "Bar Pressure", "value": "15 bar"},
            ],
        },
        {
            "itemId": "e4",
            "title": "Gaggia Classic Pro Espresso Machine",
            "price": {"value": "449.00", "currency": "USD"},
            "condition": "New",
            "localizedAspects": [
                {"name": "Brand", "value": "Gaggia"},
                {"name": "Type", "value": "Semi-Automatic"},
                {"name": "Bar Pressure", "value": "9 bar"},
            ],
        },
    ]

    derived = CatalogIntelligenceService._extract_item_stats(sample_items, marketplace_id="EBAY_US")
    assert derived["price_stats"]["min"] == 249.0
    assert derived["price_stats"]["max"] == 1299.0
    assert "Breville" in derived["popular_brands"]
    assert "Type" in derived["aspect_distributions"]

    # Way 1: Guidance with NO budget yet -> asks budget with real price quartiles & real DB options
    res1 = ProactiveProductEducationAdvisor.advise(
        product="Espresso Machine",
        use_case="home coffee",
        items=sample_items,
        constraints={"search_evidence": derived},
    )
    assert res1["pending_slot"]["field"] == "price_max"
    assert "Breville" in res1["speech_response"]
    assert "Semi-Automatic" in res1["speech_response"]
    assert "Intel Core" not in res1["speech_response"]
    assert len(res1["suggested_chips"]) >= 3

    # Way 2: Budget already provided -> asks next unanswered DB aspect dynamically (not budget again!)
    res2 = ProactiveProductEducationAdvisor.advise(
        product="Espresso Machine",
        use_case="home coffee",
        items=sample_items,
        constraints={"price_max": 600, "search_evidence": derived},
    )
    assert res2["pending_slot"]["field"] != "price_max"
    assert res2["pending_slot"]["slot_type"] == "aspect"
    assert len(res2["suggested_chips"]) >= 2


def test_policy_accepts_pending_question_and_case_insensitive_grounding():
    from backend.conversation.policy import TurnPolicy
    from backend.domain.contracts import Operation, PatchItem, RequestContext, RequirementPatch, TurnInterpretation

    interp = TurnInterpretation(
        operation=Operation.ANSWER_SLOT,
        pending_slot_answer=True,
        patch=RequirementPatch(
            changes=(PatchItem(field="price_max", operation="SET", value=500, source_text="Under 500"),)
        ),
    )
    state = {
        "intent_id": "i1",
        "pending_question": {"field": "price_max", "text": "What is your budget?", "intent_id": "i1"},
    }
    decision = TurnPolicy.decide("under 500", interp, RequestContext(), state)
    assert decision.operation == Operation.ANSWER_SLOT
    assert decision.reason_code != "UNGROUNDED_INTERPRETATION"
    assert decision.reason_code != "NO_MATCHED_PENDING_QUESTION"


def test_contracts_search_plan_accepts_discovery_snapshot():
    from backend.domain.contracts import CanonicalProductIdentity, DiscoverySnapshot, SearchPlan

    snap = DiscoverySnapshot(
        product_identity=CanonicalProductIdentity(name="espresso machine", head_noun="espresso machine"),
        resolved_category_id="38252",
        resolved_category_name="Espresso & Cappuccino Machines",
    )
    plan = SearchPlan(intent_id="i1", query_version=1, search_fingerprint="fp1", discovery=snap)
    assert plan.discovery.resolved_category_id == "38252"


def test_redis_adapter_fallback_no_recursion():
    from backend.storage.redis_adapter import RedisCacheAdapter

    class DummyStore:
        def __init__(self):
            self.db = {}
            self.reentered = False

        def _db_cache_put(self, ns, k, v, ttl_seconds=60.0):
            self.db[(ns, k)] = v

        def _db_cache_get(self, ns, k):
            return self.db.get((ns, k))

        def cache_get(self, ns, k):
            self.reentered = True
            raise AssertionError("Should never re-enter cache_get from RedisCacheAdapter!")

    class FailingRedis:
        def get(self, key):
            raise RuntimeError("Redis connection reset")

        def set(self, key, val, ex=60):
            raise RuntimeError("Redis connection reset")

    store = DummyStore()
    adapter = RedisCacheAdapter(fallback_store=store)
    adapter._client = FailingRedis()
    adapter._is_available = True

    adapter.set("catalog:intel", "k1", {"brands": ["Breville"]}, ttl_seconds=60)
    val = adapter.get("catalog:intel", "k1")
    assert val == {"brands": ["Breville"]}
    assert store.reentered is False


def test_dashboard_does_not_leak_gateway_token():
    from fastapi.testclient import TestClient
    from artemis.core.config import settings
    from artemis.gateway.server import app

    orig = settings.GATEWAY_AUTH_TOKEN
    try:
        settings.GATEWAY_AUTH_TOKEN = "SUPER_SECRET_TEST_TOKEN_999"
        client = TestClient(app)
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "SUPER_SECRET_TEST_TOKEN_999" not in resp.text
    finally:
        settings.GATEWAY_AUTH_TOKEN = orig
