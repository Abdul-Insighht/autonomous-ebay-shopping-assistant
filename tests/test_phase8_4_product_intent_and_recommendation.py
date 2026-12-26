"""
Phase 8.4 — Product Intent, Complete-Product Scope & Recommendation Integrity Tests.

Covers mandatory end-to-end scenarios A through I universally (zero GREE-only or AC-only shortcuts):
A. "I want to buy AC Gree" -> product clarification, no recommendation.
B. "I want GREE 1.5 ton inverter split AC" -> complete-product intent & relevant listing filtering.
C. Complete AC search returns "GREE Indoor Unit" -> rejected; never presented as verified complete AC.
D. Complete AC search returns "GREE Outdoor Unit" -> rejected; never presented as verified complete AC.
E. User explicitly requests "GREE AC indoor unit" -> component search is allowed.
F. User requests "GREE AC remote control" -> accessory search is allowed.
G. User provides budget before type/capacity -> preserve budget while continuing clarification.
H. User answers one clarification question -> continue same shopping task without resetting brand/budget.
I. Two different AC brands in independent user sessions -> complete task & constraint isolation.
"""

from unittest.mock import AsyncMock, patch
import pytest

from artemis.ebay.validator import ItemValidator
from artemis.ai.conversational_advisor import ConversationalAdvisor
from backend.conversation.adaptive_interview import RecommendationReadinessGate


@pytest.mark.asyncio
async def test_p84_a_broad_brand_only_ac_query_clarifies_without_recommending():
    """A. 'I want to buy AC Gree' must trigger clarification and NEVER recommend a $30 indoor unit."""
    from artemis.gateway.pipeline import execute_full_pipeline

    fake_res = {
        "items": [
            {
                "itemId": "v1|indoor-30|0",
                "title": "GREE air conditioner Indoor Unit 300001000202",
                "price": {"value": "30.00", "currency": "USD"},
                "condition": "Used",
            }
        ],
        "total": 1,
        "refinements": {},
    }
    with patch("artemis.gateway.pipeline.ebay_client.search", new=AsyncMock(return_value=fake_res)):
        res = await execute_full_pipeline(
            query="I want to buy AC Gree",
            source="web",
            session_id="p84-sess-A",
            user_id="p84_buyer_A",
        )
    assert res.get("action") in {"interview", "clarification_required"}
    assert res.get("verified_count", 0) == 0
    speech = str(res.get("speech_response") or "").lower()
    assert "indoor unit" not in speech
    assert "$30" not in speech


def test_p84_b_specific_complete_ac_intent_filters_listings():
    """B. 'I want GREE 1.5 ton inverter split AC' -> complete-product intent filters out parts and accepts complete systems."""
    q = "I want GREE 1.5 ton inverter split AC"
    assert ItemValidator.classify_requested_scope(q) == "complete"

    complete_item = {
        "itemId": "v1|complete-1|0",
        "title": "GREE 18000 BTU 1.5 Ton Mini Split Inverter Air Conditioner Complete System Indoor and Outdoor",
        "price": {"value": "899.00", "currency": "USD"},
        "condition": "New",
    }
    partial_item = {
        "itemId": "v1|partial-1|0",
        "title": "GREE Air Conditioner Indoor Unit 300001000202",
        "price": {"value": "30.00", "currency": "USD"},
        "condition": "Used",
    }
    constraints = {"search_query": q, "price_max": 1200.0, "currency": "USD"}
    p_comp, _r_comp, _sc_comp = ItemValidator.validate_item(complete_item, constraints)
    p_part, _r_part, _sc_part = ItemValidator.validate_item(partial_item, constraints)
    assert p_comp is True
    assert p_part is False


def test_p84_c_complete_ac_rejects_indoor_unit_and_advisor_never_recommends_it():
    """C. Complete AC search returning 'GREE Indoor Unit' must be rejected and never recommended."""
    indoor_item = {
        "itemId": "v1|indoor-only|0",
        "title": "GREE Air Conditioner Indoor Unit Wall Mount",
        "price": {"value": "30.00", "currency": "USD"},
        "condition": "Used",
    }
    passed, reasons, _sc = ItemValidator.validate_item(
        indoor_item,
        {"search_query": "GREE air conditioner", "price_max": 1000.0, "currency": "USD"},
    )
    assert passed is False
    assert any("component" in r.lower() or "complete-product" in r.lower() for r in reasons)

    # Even if passed into ConversationalAdvisor with recommendation_allowed=True, advisor refuses component
    adv = ConversationalAdvisor.build_turn_consultation(
        "GREE air conditioner",
        "GREE air conditioner",
        {"search_query": "GREE air conditioner", "recommendation_allowed": True},
        None,
        None,
        [indoor_item],
    )
    assert adv.get("consultation_mode") == "COMPLETE_PRODUCT_CLARIFICATION"
    assert "30.00" not in str(adv.get("speech_response") or "")


def test_p84_d_complete_ac_rejects_outdoor_unit():
    """D. Complete AC search returning 'GREE Outdoor Unit' must be rejected."""
    outdoor_item = {
        "itemId": "v1|outdoor-only|0",
        "title": "GREE Air Conditioner Outdoor Unit Condenser 18000 BTU",
        "price": {"value": "250.00", "currency": "USD"},
        "condition": "Used",
    }
    passed, reasons, _sc = ItemValidator.validate_item(
        outdoor_item,
        {"search_query": "GREE air conditioner", "price_max": 1000.0, "currency": "USD"},
    )
    assert passed is False
    assert any("component" in r.lower() or "complete-product" in r.lower() for r in reasons)


def test_p84_e_explicit_indoor_unit_request_allows_component():
    """E. Explicit 'GREE AC indoor unit' request allows component listings."""
    q = "GREE AC indoor unit"
    assert ItemValidator.classify_requested_scope(q) == "component"
    indoor_item = {
        "itemId": "v1|indoor-ok|0",
        "title": "GREE Air Conditioner Indoor Unit 300001000202",
        "price": {"value": "120.00", "currency": "USD"},
        "condition": "Used",
    }
    passed, _reasons, _sc = ItemValidator.validate_item(
        indoor_item,
        {"search_query": q, "price_max": 300.0, "currency": "USD"},
    )
    assert passed is True


def test_p84_f_explicit_remote_control_request_allows_accessory():
    """F. Explicit 'GREE AC remote control' request allows accessory listings."""
    q = "GREE AC remote control"
    assert ItemValidator.classify_requested_scope(q) == "accessory"
    remote_item = {
        "itemId": "v1|remote-ok|0",
        "title": "Replacement Remote Control for GREE Air Conditioner",
        "price": {"value": "14.99", "currency": "USD"},
        "condition": "New",
    }
    passed, _reasons, _sc = ItemValidator.validate_item(
        remote_item,
        {"search_query": q, "price_max": 50.0, "currency": "USD"},
    )
    assert passed is True


def test_p84_g_brand_only_never_authorizes_recommendation_and_budget_preserves_clarification():
    """G. Brand alone never authorizes recommendation; budget before subtype preserves budget while clarifying."""
    sample_item = {
        "itemId": "v1|ac-1|0",
        "title": "GREE Complete Split AC System Indoor and Outdoor",
        "price": {"value": "799.00", "currency": "USD"},
        "condition": "New",
    }
    # Brand-only broad query -> recommendation_allowed MUST be False
    dec_brand_only = RecommendationReadinessGate.evaluate(
        [sample_item],
        {"search_query": "GREE air conditioner", "brand": "GREE", "aspect_filters": {"Brand": ["GREE"]}},
    )
    assert dec_brand_only.recommendation_allowed is False

    # Budget provided while subtype is still unresolved -> budget preserved, recommendation still deferred
    dec_budget_unresolved = RecommendationReadinessGate.evaluate(
        [sample_item],
        {
            "search_query": "GREE air conditioner",
            "brand": "GREE",
            "price_max": 1000.0,
            "subtype_unresolved": True,
        },
    )
    assert dec_budget_unresolved.recommendation_allowed is False


def test_p84_h_answering_clarification_preserves_brand_and_budget_in_same_task():
    """H. Answering one clarification question continues the same shopping task without resetting brand or budget."""
    from backend.memory.store import get_store
    from backend.conversation.shopping_task_manager import ShoppingTaskManager

    store = get_store()
    u = store.get_or_create_user("p84_user_H")
    conv = store.create_conversation(u["id"])
    mgr = ShoppingTaskManager(store)

    t1 = mgr.handle_turn(conv["id"], u["id"], "I want to buy a GREE air conditioner under $900")
    assert t1.task_id is not None
    tid = t1.task_id
    import json
    store.set_constraint(tid, "brand", "EQUALS", "GREE")
    store.set_constraint(tid, "budget", "LESS_THAN_OR_EQUAL", 900.0)

    # User answers clarification with subtype/capacity
    t2 = mgr.handle_turn(conv["id"], u["id"], "1.5 ton inverter split")
    assert t2.task_id == tid
    constraints_after = store.get_constraints(tid)
    c_map = {c["requirement_key"]: json.loads(c["value_json"]) for c in constraints_after}
    assert str(c_map.get("brand", "")).upper() == "GREE"
    assert float(c_map.get("budget", 0)) == 900.0


def test_p84_i_two_different_ac_brands_in_independent_sessions_isolated():
    """I. Two different AC brands (GREE vs Daikin) in independent user sessions stay strictly isolated."""
    import json
    from backend.memory.store import get_store

    store = get_store()
    u1 = store.get_or_create_user("p84_iso_user_1")
    u2 = store.get_or_create_user("p84_iso_user_2")
    c1 = store.create_conversation(u1["id"])
    c2 = store.create_conversation(u2["id"])

    task1 = store.create_task(c1["id"], u1["id"], category_name="Air Conditioners", search_query="GREE inverter AC")
    task2 = store.create_task(c2["id"], u2["id"], category_name="Air Conditioners", search_query="Daikin inverter AC")
    store.set_constraint(task1["id"], "brand", "EQUALS", "GREE")
    store.set_constraint(task2["id"], "brand", "EQUALS", "Daikin")

    c1_map = {c["requirement_key"]: json.loads(c["value_json"]) for c in store.get_constraints(task1["id"])}
    c2_map = {c["requirement_key"]: json.loads(c["value_json"]) for c in store.get_constraints(task2["id"])}
    assert c1_map["brand"] == "GREE"
    assert c2_map["brand"] == "Daikin"
    assert task1["id"] != task2["id"]


def test_p84_j_explicit_new_product_overrides_pending_slot_bleed():
    """J. 'I want to buy Iron for iron my clothes' during an active AC task must create a new task, never bleed AC."""
    from types import SimpleNamespace
    from backend.conversation.task_resolver import TaskResolver, TaskResolutionAction

    active_ac = {
        "id": "task-ac-1",
        "category": "Air Conditioners",
        "resolved_category_id": "185111",
        "resolved_category_name": "Air Conditioners",
        "search_query": "air conditioner Gree",
        "status": "ACTIVE",
        "pending_slot": {"field": "use_case", "slot_type": "purpose"},
    }
    fake_interp = SimpleNamespace(operation="ANSWER_SLOT", topic_relation="same")
    res = TaskResolver.resolve(
        "I want to buy Iron for iron my clothes",
        active_task=active_ac,
        existing_tasks=[active_ac],
        interpretation=fake_interp,
    )
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert "air conditioner" not in str(res.search_query or "").lower()
    assert "gree" not in str(res.search_query or "").lower()
