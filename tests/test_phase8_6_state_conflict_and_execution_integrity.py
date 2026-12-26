"""
Phase 8.6 — StateConflict Recovery, Search Execution Integrity & Recommendation Delivery Tests (A–L).

Verifies:
A. New travel bag request with no previous task -> CREATE_TASK (not cart-hijacked by 'in' inside 'travelling').
B. GREE AC active task -> new travel bag request -> creates distinct travel bag task without StateConflict.
C. Travel bag active task -> new clothes iron request -> creates distinct iron task.
D. Genuine clarification answer continues the existing task.
E. StateConflict occurs once -> retry succeeds with correct current task & explicit execution_outcome.
F. StateConflict occurs twice -> truthful STATE_CONFLICT failure response, no generic search-updated lie, no stale products.
G. Previous task has cached items -> new task fails -> previous items must NOT appear as new-task results.
H. New task and old task have different intent IDs and task IDs.
I. Restore a paused task -> original requirements and task ID restored.
J. Two concurrent requests -> optimistic concurrency (StateConflict) remains intact.
K. Recommendation request ('I want to buy Bag for travelling, suggest best bags for travelling') -> never generic status-only fallback.
L. No failed request is marked SUCCESS or recommendation-complete.
"""

import asyncio
from unittest.mock import AsyncMock, patch
import pytest

from backend.conversation.task_resolver import TaskResolver, TaskResolutionAction
from backend.conversation.shopping_task_manager import ShoppingTaskManager
from backend.memory.store import get_store
from backend.storage.shopping_state import StateConflict


def test_p86_a_new_travel_bag_request_creates_task_not_cart_hijack():
    """A. 'I want to buy Bag for travelling, suggest best bags for travelling' with no active task -> CREATE_TASK."""
    q = "I want to buy Bag for travelling , suggest best bags for travelling"
    res = TaskResolver.resolve(q, active_task=None, existing_tasks=[])
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert res.category_id is not None
    assert "bag" in str(res.search_query or res.product_head or "").lower()


def test_p86_b_gree_ac_to_travel_bag_creates_distinct_task():
    """B. Active GREE AC task -> new travel bag request -> CREATE_TASK with pause_current=True."""
    active_ac = {
        "id": "task-p86-ac",
        "category": "Air Conditioners",
        "resolved_category_id": "185111",
        "resolved_category_name": "Air Conditioners",
        "search_query": "GREE air conditioner",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "I want to buy Bag for travelling , suggest best bags for travelling",
        active_task=active_ac,
        existing_tasks=[active_ac],
    )
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert res.should_pause_current is True
    assert res.category_id != "185111"


def test_p86_c_travel_bag_to_clothes_iron_creates_distinct_task():
    """C. Active Travel Bag task -> new clothes iron request -> CREATE_TASK."""
    active_bag = {
        "id": "task-p86-bag",
        "category": "Backpacks & Bags",
        "resolved_category_id": "260988",
        "resolved_category_name": "Backpacks & Bags",
        "search_query": "travel bag",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "I want to buy Iron for iron my clothes",
        active_task=active_bag,
        existing_tasks=[active_bag],
    )
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert res.should_pause_current is True
    assert res.category_id != "260988"


def test_p86_d_genuine_clarification_answer_continues_travel_bag_task():
    """D. Genuine clarification answer ('waterproof carry-on under $80') continues existing travel bag task."""
    active_bag = {
        "id": "task-p86-bag-2",
        "category": "Backpacks & Bags",
        "resolved_category_id": "260988",
        "resolved_category_name": "Backpacks & Bags",
        "search_query": "travel bag",
        "status": "ACTIVE",
        "pending_slot": {"field": "budget", "slot_type": "budget"},
    }
    res = TaskResolver.resolve("under $80", active_task=active_bag, existing_tasks=[active_bag])
    assert res.action == TaskResolutionAction.CONTINUE_TASK


@pytest.mark.asyncio
async def test_p86_e_state_conflict_once_retries_and_succeeds():
    """E. StateConflict occurs once -> retry succeeds with current request result & explicit outcome."""
    from artemis.gateway import pipeline

    call_count = {"n": 0}

    async def flaky_inner(**kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise StateConflict("Simulated version mismatch on first attempt")
        return {
            "action": "search",
            "query": kwargs["query"],
            "items": [{"itemId": "v1|bag1|0", "title": "Carry-On Travel Duffel Bag", "price": {"value": "65.00", "currency": "USD"}}],
            "verified_count": 1,
            "speech_response": "I found a Carry-On Travel Duffel Bag for $65.00.",
            "constraints": {"search_query": "travel bag"},
        }

    with patch.object(pipeline, "_execute_full_pipeline_inner", side_effect=flaky_inner):
        res = await pipeline.execute_full_pipeline(
            query="I want to buy Bag for travelling",
            session_id="p86-retry-ok",
            user_id="p86_u_e",
        )
    assert call_count["n"] == 2
    assert res["execution_outcome"] == "SUCCESS"
    assert res["verified_count"] == 1
    assert "Carry-On Travel Duffel Bag" in res["speech_response"]


@pytest.mark.asyncio
async def test_p86_f_g_l_double_state_conflict_returns_truthful_error_never_stale_items():
    """F, G, L. Double StateConflict returns truthful STATE_CONFLICT, never stale previous items, never SUCCESS."""
    from artemis.gateway import pipeline

    sid = "p86-double-conflict"
    # Seed stale previous-task items into session cache
    pipeline._session_active_states[sid] = {
        "user_id": "p86_u_f",
        "search_query": "GREE air conditioner",
        "items": [{"itemId": "v1|stale-ac|0", "title": "STALE GREE AC", "price": {"value": "599.00", "currency": "USD"}}],
    }

    async def always_conflict(**kwargs):
        raise StateConflict("Persistent task identity conflict")

    try:
        with patch.object(pipeline, "_execute_full_pipeline_inner", side_effect=always_conflict):
            res = await pipeline.execute_full_pipeline(
                query="I want to buy Bag for travelling, suggest best bags for travelling",
                session_id=sid,
                user_id="p86_u_f",
            )
        assert res["execution_outcome"] == "STATE_CONFLICT"
        assert res["execution_outcome"] != "SUCCESS"
        assert res["action"] == "state_conflict"
        assert res["recoverable"] is True
        assert res["preserved_query"] == "I want to buy Bag for travelling, suggest best bags for travelling"
        assert res["items"] == []
        assert res["verified_count"] == 0
        speech = str(res["speech_response"]).lower()
        assert "updated your" not in speech
        assert "here are your current options" not in speech
        assert "stale gree ac" not in speech
    finally:
        pipeline._session_active_states.pop(sid, None)


def test_p86_h_i_new_task_distinct_ids_and_restore_preserves_original_task():
    """H & I. GREE AC -> Travel Bag -> Clothes Iron creates distinct task IDs, and restore returns original AC task."""
    import json
    store = get_store()
    u = store.get_or_create_user("p86_journey_user")
    conv = store.create_conversation(u["id"])
    mgr = ShoppingTaskManager(store)

    t_ac = mgr.handle_turn(conv["id"], u["id"], "I want to buy a GREE air conditioner under $900")
    assert t_ac.task_id is not None
    store.set_constraint(t_ac.task_id, "brand", "EQUALS", "GREE")

    t_bag = mgr.handle_turn(conv["id"], u["id"], "I want to buy Bag for travelling , suggest best bags for travelling")
    assert t_bag.task_id is not None
    assert t_bag.task_id != t_ac.task_id

    t_iron = mgr.handle_turn(conv["id"], u["id"], "I want to buy Iron for iron my clothes")
    assert t_iron.task_id is not None
    assert t_iron.task_id not in {t_ac.task_id, t_bag.task_id}

    t_restored = mgr.handle_turn(conv["id"], u["id"], "go back to the air conditioner search")
    assert t_restored.task_id == t_ac.task_id
    c_map = {c["requirement_key"]: json.loads(c["value_json"]) for c in store.get_constraints(t_ac.task_id)}
    assert c_map.get("brand") == "GREE"


def test_p86_j_optimistic_concurrency_still_enforced():
    """J. Optimistic concurrency protection (stale expected_version) still raises StateConflict."""
    from artemis.memory.database import db_manager

    sid = "p86-occ-sess"
    iid = db_manager.create_shopping_intent(
        session_id=sid,
        product_category="Travel Bags",
        target_query="travel bag",
        status="INTERVIEWING",
    )
    st1 = db_manager.commit_intent_state(sid, iid, {"search_query": "travel bag", "price_max": 100}, expected_version=0)
    assert st1["state_version"] == 1
    # Committing again with stale expected_version=0 must raise StateConflict
    with pytest.raises(StateConflict):
        db_manager.commit_intent_state(sid, iid, {"search_query": "travel bag", "price_max": 80}, expected_version=0)


@pytest.mark.asyncio
async def test_p86_k_travel_bag_recommendation_request_never_generic_fallback():
    """K. 'I want to buy Bag for travelling, suggest best bags for travelling' returns real clarification/search, never generic fallback."""
    from artemis.gateway.pipeline import execute_full_pipeline

    fake_res = {
        "items": [
            {
                "itemId": "v1|bag-travel-1|0",
                "title": "Waterproof Carry-On Travel Backpack Duffel Bag 40L",
                "price": {"value": "59.99", "currency": "USD"},
                "condition": "New",
            }
        ],
        "total": 1,
        "refinements": {},
    }
    with patch("artemis.gateway.pipeline.ebay_client.search", new=AsyncMock(return_value=fake_res)):
        res = await execute_full_pipeline(
            query="I want to buy Bag for travelling , suggest best bags for travelling",
            source="web",
            session_id="p86-k-sess",
            user_id="p86_u_k",
        )
    assert res.get("execution_outcome") in {"SUCCESS", "CLARIFICATION_REQUIRED"}
    speech = str(res.get("speech_response") or "").lower()
    assert "i've updated your items search with the latest details" not in speech
