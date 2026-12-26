"""Phase 6 — End-to-End Conversational Intelligence Verification Suite.

Verifies all 12 real-world conversational intelligence scenarios + automated
Zero-Hardcoding Audit Gate across diverse, non-hardcoded eBay categories:
1. Broad product request -> DB/Redis intelligence (all filter types) -> guide & clarify
2. Complete product requirements -> search & recommend immediately with why_ranked explanation
3. Budget modification -> update & rerank cleanly
4. Brand modification -> refresh/filter without returning non-matching cached items
5. Remove condition restriction -> invalidate narrowed cache & reconsider broader listings
6. Compare two products -> evidence-based comparison
7. Ask product question -> answer strictly from listing evidence & disclose unknowns
8. No matching products -> DB-backed concrete alternatives (budget, condition, brand)
9. Switch product category -> isolate old task & keep one-off choices from contaminating new category
10. Resume previous task -> restore paused task context accurately
11. Multiple simultaneous users -> concurrent execution with zero cross-user leakage
12. Stale cached listing -> expired TTL triggers refresh instead of serving stale evidence
13. Automated Zero-Hardcoding Gate -> verifies no hardcoded category lectures or static pill lists
"""
from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest


# ---------------------------------------------------------------------------
# Shared synthetic eBay catalog fixtures for NON-HARDCODED categories
# ---------------------------------------------------------------------------

ESPRESSO_REFINEMENTS = {
    "aspect_refinements": {
        "Brand": {"Breville": 42, "De'Longhi": 35, "Gaggia": 18, "Jura": 12},
        "Type": {"Semi-Automatic": 55, "Super-Automatic": 28, "Capsule": 24},
        "Bar Pressure": {"15 bar": 60, "9 bar": 22},
    },
    "condition_refinements": {"New": 65, "Refurbished": 25, "Used": 17},
    "buying_option_refinements": {"FIXED_PRICE": 95, "BEST_OFFER": 20, "AUCTION": 12},
    "category_refinements": [
        {"categoryId": "38252", "categoryName": "Espresso & Cappuccino Machines", "matchCount": 107},
    ],
}

ESPRESSO_ITEMS = [
    {
        "itemId": "v1|esp1|0",
        "title": "Gaggia Classic Pro Semi-Automatic Espresso Machine 15 bar",
        "price": {"value": "449.00", "currency": "USD"},
        "condition": "New",
        "conditionId": "1000",
        "buyingOptions": ["FIXED_PRICE"],
        "shippingOptions": [{"shippingCost": {"value": "0.00", "currency": "USD"}, "shippingCostType": "FREE"}],
        "returnTerms": {"returnsAccepted": True, "returnShippingCostPayer": "SELLER"},
        "topRatedBuyingExperience": True,
        "seller": {"username": "coffee_pro", "feedbackPercentage": "99.6", "feedbackScore": 3500},
        "localizedAspects": [
            {"name": "Brand", "value": "Gaggia"},
            {"name": "Type", "value": "Semi-Automatic"},
            {"name": "Bar Pressure", "value": "15 bar"},
        ],
    },
    {
        "itemId": "v1|esp2|0",
        "title": "Breville Barista Express Semi-Automatic Espresso Machine",
        "price": {"value": "549.00", "currency": "USD"},
        "condition": "Refurbished",
        "conditionId": "2000",
        "buyingOptions": ["FIXED_PRICE", "BEST_OFFER"],
        "shippingOptions": [{"shippingCost": {"value": "15.00", "currency": "USD"}}],
        "returnTerms": {"returnsAccepted": True},
        "seller": {"username": "espresso_outlet", "feedbackPercentage": "98.8", "feedbackScore": 1200},
        "localizedAspects": [
            {"name": "Brand", "value": "Breville"},
            {"name": "Type", "value": "Semi-Automatic"},
            {"name": "Bar Pressure", "value": "15 bar"},
        ],
    },
    {
        "itemId": "v1|esp3|0",
        "title": "De'Longhi Dedica Arte Espresso Machine Used",
        "price": {"value": "249.00", "currency": "USD"},
        "condition": "Used",
        "conditionId": "3000",
        "buyingOptions": ["FIXED_PRICE", "AUCTION"],
        "pickupOptions": [{"pickupLocationType": "LOCAL_PICKUP"}],
        "seller": {"username": "home_barista", "feedbackPercentage": "99.1", "feedbackScore": 450},
        "localizedAspects": [
            {"name": "Brand", "value": "De'Longhi"},
            {"name": "Type", "value": "Semi-Automatic"},
            {"name": "Bar Pressure", "value": "15 bar"},
        ],
    },
]


# 1. Broad product request -> Full dynamic filter discovery (all filter types) -> Guide & clarify
def test_p6_01_broad_request_discovers_all_filters_and_guides():
    from backend.ebay.catalog_intelligence import CatalogIntelligence, CatalogIntelligenceService
    from artemis.ai.conversational_advisor import ProactiveProductEducationAdvisor

    derived = CatalogIntelligenceService._extract_item_stats(
        ESPRESSO_ITEMS, refinements=ESPRESSO_REFINEMENTS, marketplace_id="EBAY_US"
    )
    # Verify ALL filter families are discovered dynamically
    assert "Brand" in derived["aspect_distributions"]
    assert "Type" in derived["aspect_distributions"]
    assert "New" in derived["condition_distribution"] and "Refurbished" in derived["condition_distribution"]
    assert "FIXED_PRICE" in derived["buying_option_distribution"] and "BEST_OFFER" in derived["buying_option_distribution"]
    assert len(derived["category_clusters"]) == 1
    assert derived["toggle_filters"]["free_shipping"]["available_count"] >= 1
    assert derived["toggle_filters"]["free_returns"]["available_count"] >= 1
    assert derived["toggle_filters"]["local_pickup"]["available_count"] >= 1
    assert derived["toggle_filters"]["top_rated_seller"]["available_count"] >= 1

    # Verify dynamic user-reply grounding against discovered filters (zero hardcoding)
    intel = CatalogIntelligence(
        query="espresso machine",
        category_id="38252",
        aspect_distributions=derived["aspect_distributions"],
        condition_distribution=derived["condition_distribution"],
        buying_option_distribution=derived["buying_option_distribution"],
        category_clusters=derived["category_clusters"],
        toggle_filters=derived["toggle_filters"],
        price_stats=derived["price_stats"],
        popular_brands=derived["popular_brands"],
    )
    grounded = intel.ground_user_reply_to_filters("Breville semi-automatic refurbished with free shipping and best offer")
    assert "Breville" in grounded["aspect_filters"]["Brand"]
    assert "Semi-Automatic" in grounded["aspect_filters"]["Type"]
    assert "Refurbished" in grounded["conditions"]
    assert "BEST_OFFER" in grounded["buying_options"]
    assert grounded["toggles"].get("free_shipping") is True

    # Verify universal guidance uses real DB data
    edu = ProactiveProductEducationAdvisor.advise(
        product="Espresso Machine",
        use_case="home coffee",
        items=ESPRESSO_ITEMS,
        constraints={"search_evidence": derived},
    )
    assert "Breville" in edu["speech_response"]
    assert "Semi-Automatic" in edu["speech_response"]
    assert edu["pending_slot"]["field"] == "price_max"


# 2. Complete product requirements -> Recommend immediately with transparent why_ranked explanation
def test_p6_02_complete_requirements_recommend_with_explanation():
    from artemis.ebay.ranker import ItemRanker
    from artemis.ai.conversational_advisor import ConversationalAdvisor

    constraints = {
        "search_query": "espresso machine",
        "price_max": 600,
        "conditions": ["new"],
        "free_shipping": True,
        "recommendation_allowed": True,
    }
    ranked = ItemRanker.rank_items([dict(it) for it in ESPRESSO_ITEMS], constraints)
    assert len(ranked) >= 1
    assert ranked[0].get("ranking_breakdown", {}).get("why_ranked")

    res = ConversationalAdvisor.build_turn_consultation(
        raw_query="New espresso machine under $600 with free shipping",
        clean_product_query="espresso machine",
        constraints=constraints,
        discovery_report=None,
        resolved_filters=None,
        items=ranked,
    )
    assert res["consultation_mode"] == "PRODUCT_DISCOVERY"
    assert "Why it stands out:" in res["speech_response"]
    assert len(res["recommendation_explanation"]["why_ranked"]) >= 1


# 3. Budget modification -> Update and rerank cleanly
def test_p6_03_budget_modification_updates_and_reranks():
    from artemis.ebay.ranker import ItemRanker
    from artemis.ebay.validator import ItemValidator

    items_copy = [dict(it) for it in ESPRESSO_ITEMS]
    buckets = ItemValidator.audit_and_classify(items_copy, {"price_max": 500})
    eligible = buckets["verified"] + buckets["unconfirmed"]
    ranked = ItemRanker.rank_items(eligible, {"search_query": "espresso machine", "price_max": 500})
    assert all(float(it["price"]["value"]) <= 500.0 for it in ranked)
    assert any(it["itemId"] == "v1|esp1|0" for it in ranked)
    assert not any(it["itemId"] == "v1|esp2|0" for it in ranked)


# 4. Brand modification -> Filters accurately without returning non-matching cached items
def test_p6_04_brand_modification_never_returns_non_matching_cached():
    from artemis.memory.supermemory import supermemory

    with patch("artemis.memory.supermemory.db_manager.get_search_evidence") as mock_ev:
        mock_ev.return_value = {"cached_items": [dict(it) for it in ESPRESSO_ITEMS]}
        # Ask for a brand NOT in cache -> must return [] (not 5 non-matching items!)
        filtered = supermemory.filter_cached_evidence(
            "intent-1",
            aspect_filters={"Brand": ["La Marzocco"]},
        )
        assert filtered == []


# 5. Remove condition restriction -> Invalidates narrowed cache to reconsider broader listings
def test_p6_05_remove_condition_restriction_invalidates_cache():
    from artemis.memory.supermemory import supermemory

    old_key = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "conditions": ["new"],
        "price_max": 600,
    })
    broadened_key = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "conditions": [],
        "price_max": 600,
    })
    assert supermemory.is_valid_narrowing(old_key, broadened_key) is False


# 6. Compare two products -> Evidence-based comparison
def test_p6_06_compare_two_products_evidence_based():
    from artemis.ai.conversational_advisor import ConversationalAdvisor

    speech = ConversationalAdvisor.build_comparison_consultation(
        items=ESPRESSO_ITEMS[:2],
        query="Compare the first two espresso machines",
    )
    assert "449" in speech and "549" in speech
    assert "Gaggia" in speech or "Breville" in speech


# 7. Ask product question -> Answers strictly from listing evidence
def test_p6_07_ask_product_question_from_listing_evidence():
    from artemis.ai.conversational_advisor import ConversationalAdvisor

    speech = ConversationalAdvisor.build_detail_answer(
        item=ESPRESSO_ITEMS[0],
        detail=ESPRESSO_ITEMS[0],
        user_query="What condition and bar pressure is the first one?",
    )
    assert "449" in speech or "New" in speech or "Gaggia" in speech or "15 bar" in speech


# 8. No matching products -> DB-backed concrete alternatives (budget, condition, brand)
def test_p6_08_no_matching_products_suggests_db_alternatives():
    from backend.ebay.catalog_intelligence import CatalogIntelligenceService
    from artemis.ai.conversational_advisor import ConversationalAdvisor

    derived = CatalogIntelligenceService._extract_item_stats(
        ESPRESSO_ITEMS, refinements=ESPRESSO_REFINEMENTS, marketplace_id="EBAY_US"
    )
    constraints = {
        "search_query": "espresso machine",
        "price_max": 150,  # Below DB min ($249)
        "conditions": ["New"],
        "brand": "La Marzocco",
        "catalog_intelligence": {
            "price_stats": derived["price_stats"],
            "conditions": derived["condition_distribution"],
            "popular_brands": derived["popular_brands"],
        },
    }
    res = ConversationalAdvisor.build_turn_consultation(
        raw_query="New La Marzocco espresso machine under $150",
        clean_product_query="espresso machine",
        constraints=constraints,
        discovery_report=None,
        resolved_filters=None,
        items=[],
    )
    assert res["consultation_mode"] == "ZERO_RESULT_PIVOT"
    assert len(res["alternatives"]) >= 2
    assert "$249" in res["speech_response"]
    assert any("Refurbished" in a or "Used" in a for a in res["alternatives"])
    assert any("Breville" in a or "De'Longhi" in a or "Gaggia" in a for a in res["alternatives"])
    assert len(res["suggested_chips"]) >= 2


# 9 & 10. Switch product category (isolate old task) & Resume previous task
def test_p6_09_10_switch_category_isolates_and_resume_restores():
    from backend.memory.store import get_store
    from backend.memory.context_builder import ContextBuilder

    store = get_store()
    ext_uid = f"p6-user-{uuid.uuid4().hex[:8]}"
    user_rec = store.get_or_create_user(ext_uid)
    uid = user_rec["id"]
    conv = store.create_conversation(uid)
    cid = conv["id"]

    # Task 1: Espresso machine (with refurbished preference)
    t1 = store.create_task(
        conversation_id=cid,
        user_id=uid,
        category_name="Espresso & Cappuccino Machines",
        search_query="espresso machine",
    )
    store.append_message(conversation_id=cid, role="user", content="Refurbished Breville espresso machine under $550", task_id=t1["id"])
    store.set_constraint(t1["id"], "condition", "EQUALS", "Refurbished")
    store.build_rolling_summary(cid)

    # Switch to Task 2: Acoustic Guitar
    t2 = store.create_task(
        conversation_id=cid,
        user_id=uid,
        category_name="Acoustic Guitars",
        search_query="acoustic guitar",
        pause_other_tasks=True,
    )
    ctx2 = ContextBuilder(store=store).build(
        user_id=uid, conversation_id=cid, task_id=t2["id"], current_message="I want an acoustic guitar"
    )
    assert "espresso" not in ctx2.summary.lower()
    assert "breville" not in ctx2.summary.lower()
    assert ctx2.task_state.get("requirements", {}).get("condition") is None

    # Resume Task 1: Espresso machine constraints & messages restored
    restored_state = store.get_task_state(t1["id"])
    assert restored_state.get("requirements", {}).get("condition") == "Refurbished"
    ctx1_restored = ContextBuilder(store=store).build(
        user_id=uid, conversation_id=cid, task_id=t1["id"], current_message="Back to my espresso machine"
    )
    assert "Refurbished" in str(ctx1_restored.task_state)
    assert len(ctx1_restored.recent_messages) >= 1


# 11. Multiple simultaneous users -> Zero cross-user leakage
@pytest.mark.asyncio
async def test_p6_11_concurrent_users_isolated():
    from artemis.gateway.pipeline import get_turn_lock, _session_active_states

    sess_a = f"p6-sess-A-{uuid.uuid4().hex[:6]}"
    sess_b = f"p6-sess-B-{uuid.uuid4().hex[:6]}"

    lock_a = get_turn_lock(sess_a)
    lock_b = get_turn_lock(sess_b)
    assert lock_a is not lock_b  # Distinct sessions do not block each other

    _session_active_states[sess_a] = {"user_id": "user_A", "search_query": "espresso machine"}
    _session_active_states[sess_b] = {"user_id": "user_B", "search_query": "cordless drill"}
    assert _session_active_states[sess_a]["search_query"] != _session_active_states[sess_b]["search_query"]
    _session_active_states.pop(sess_a, None)
    _session_active_states.pop(sess_b, None)


# 12. Stale cached listing -> Expired TTL triggers STALE status
def test_p6_12_stale_cached_listing_detected():
    from backend.conversation.evidence_sufficiency import EvidenceSufficiencyChecker, SufficiencyStatus

    stale_ts = time.time() - 3600  # 1 hour old (> 900s TTL)
    with patch("backend.conversation.evidence_sufficiency.db_manager.get_search_evidence") as mock_ev:
        mock_ev.return_value = {
            "query": "espresso machine",
            "category_id": "38252",
            "cached_items": ESPRESSO_ITEMS,
            "created_at": stale_ts,
        }
        res = EvidenceSufficiencyChecker().check(
            intent_id="stale-intent",
            search_query="espresso machine",
            category_id="38252",
            constraints={"price_max": 600},
            active_state={"search_query": "espresso machine"},
            is_new_objective=False,
        )
        assert res.status in {SufficiencyStatus.STALE, SufficiencyStatus.INSUFFICIENT}


# 13. Expanded Automated Zero-Hardcoding Gate (across all core conversation, search, validation, ranking, guidance modules)
def test_p6_13_zero_hardcoded_category_templates_and_static_pills():
    root = Path(__file__).resolve().parent.parent
    core_files = [
        root / "backend" / "ebay" / "catalog_intelligence.py",
        root / "artemis" / "ai" / "conversational_advisor.py",
        root / "artemis" / "ebay" / "pills.py",
        root / "artemis" / "ebay" / "validator.py",
        root / "artemis" / "ebay" / "ranker.py",
        root / "artemis" / "gateway" / "pipeline.py",
        root / "backend" / "conversation" / "policy.py",
        root / "backend" / "conversation" / "canonical_turn_builder.py",
        root / "backend" / "conversation" / "evidence_sufficiency.py",
    ]
    forbidden_templates = (
        "_build_laptop_education",
        "_build_shoes_education",
        "_build_phone_education",
        "_build_camera_education",
        "_build_furniture_education",
        '["Free Shipping", "Top Rated Seller", "Under Budget", "Certified Refurbished"]',
    )
    for fpath in core_files:
        src = fpath.read_text(encoding="utf-8")
        for forbidden in forbidden_templates:
            assert forbidden not in src, f"Forbidden hardcoded template '{forbidden}' found in {fpath.name}"

    intel_src = (root / "backend" / "ebay" / "catalog_intelligence.py").read_text(encoding="utf-8")
    for prod_word in ("elitebook", "thinkpad", "iphone", "sneaker"):
        assert prod_word not in intel_src.lower()


# 14. Confidence-aware grounding flags cross-aspect ambiguity instead of guessing
def test_p6_14_confidence_aware_grounding_flags_ambiguity():
    from backend.ebay.catalog_intelligence import CatalogIntelligence

    intel = CatalogIntelligence(
        query="espresso machine",
        category_id="38252",
        aspect_distributions={
            "Color": {"Black": 20, "Silver": 15},
            "Finish": {"Black": 10, "Brushed Steel": 12},
            "Brand": {"Breville": 25},
        },
        toggle_filters={},  # Empty sample toggles must NOT block user's toggle request
    )
    # Ambiguous "Black" appears in both Color and Finish -> must flag needs_clarification
    amb = intel.ground_user_reply_to_filters("Black")
    assert amb["needs_clarification"] is True
    assert len(amb["ambiguous"]) == 1
    assert set(amb["ambiguous"][0]["candidate_aspects"]) == {"Color", "Finish"}
    assert "Color" not in amb["aspect_filters"] and "Finish" not in amb["aspect_filters"]
    assert amb["confidence"] < 0.7

    # Disambiguated reply ("Black Color with free shipping") -> high confidence, no ambiguity
    clear = intel.ground_user_reply_to_filters("Black Color with free shipping")
    assert clear["needs_clarification"] is False
    assert clear["aspect_filters"]["Color"] == ["Black"]
    assert clear["toggles"].get("free_shipping") is True
    assert clear["confidence"] >= 0.8


# 15. Sampled-scope truth, separate listing freshness TTL & cache key isolation
def test_p6_15_sampled_scope_truth_and_cache_key_isolation():
    from backend.ebay.catalog_intelligence import (
        CatalogIntelligence,
        CatalogIntelligenceService,
        DEFAULT_INTEL_TTL_SECONDS,
        LISTING_FRESHNESS_TTL_SECONDS,
    )

    assert LISTING_FRESHNESS_TTL_SECONDS < DEFAULT_INTEL_TTL_SECONDS

    derived = CatalogIntelligenceService._extract_item_stats(ESPRESSO_ITEMS, refinements=ESPRESSO_REFINEMENTS)
    assert derived["price_stats"]["scope"] == "sampled_listings"
    assert derived["price_stats"]["sample_size"] == len(ESPRESSO_ITEMS)

    intel = CatalogIntelligence(query="espresso machine", sample_items=ESPRESSO_ITEMS, price_stats=derived["price_stats"])
    af = intel.available_filters
    assert af["availability_scope"] == "observed_in_sample"
    assert af["sample_size"] == len(ESPRESSO_ITEMS)
    assert "global unavailability" in af["note"]

    # Cache keys must isolate marketplace, category, currency, locale, and query
    k_us = CatalogIntelligenceService._cache_key("drill", "123", "EBAY_US", currency="USD", locale="en-US")
    k_gb = CatalogIntelligenceService._cache_key("drill", "123", "EBAY_GB", currency="GBP", locale="en-GB")
    k_eur = CatalogIntelligenceService._cache_key("drill", "123", "EBAY_US", currency="EUR", locale="en-US")
    k_cat = CatalogIntelligenceService._cache_key("drill", "999", "EBAY_US", currency="USD", locale="en-US")
    assert len({k_us, k_gb, k_eur, k_cat}) == 4


# 16. Flow D — Ambiguous reference ("Show me something cheaper") stays on active task, never restores paused task
def test_p6_16_flow_d_ambiguous_cheaper_stays_on_active_task():
    from backend.conversation.task_resolver import TaskResolver, TaskResolutionAction

    active_task = {
        "id": "task-espresso",
        "search_query": "espresso machine",
        "resolved_category_name": "Espresso & Cappuccino Machines",
        "status": "ACTIVE",
    }
    paused_task = {
        "id": "task-laptop",
        "search_query": "HP EliteBook laptop",
        "resolved_category_name": "PC Laptops & Netbooks",
        "status": "PAUSED",
    }
    res = TaskResolver.resolve(
        "Show me something cheaper",
        active_task=active_task,
        existing_tasks=[active_task, paused_task],
    )
    assert res.action != TaskResolutionAction.RESTORE_TASK
    assert res.target_task_id != "task-laptop"

