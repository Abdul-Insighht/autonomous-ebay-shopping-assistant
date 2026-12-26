"""Phase 8 — Strict Multi-Task Isolation & Zero Cross-Task Context Leakage Acceptance Tests.

Verifies every mandatory isolation invariant in a single conversation containing
multiple independent shopping tasks (Laptop Bag, Running Shoes, Coffee Machine):
1. Product switch (Laptop Bag -> Running Shoes): zero requirement/message/product/summary leakage.
2. Resume previous product (Running Shoes -> Laptop Bag): full restoration with zero cross-task contamination.
3. Pending question interruption by new product: Laptop Bag pending_slot preserved safely.
4. Three+ products in one conversation: all 3 tasks maintain independent constraints, products, evidence, and history.
5. Cross-task product comparison guard in ConversationalOrchestrator.
6. EvidenceFreshnessPolicy task_id boundary enforcement.
"""

import time
import pytest

from artemis.memory.database import DatabaseManager
from backend.conversation.orchestrator import ConversationalOrchestrator
from backend.ebay.evidence_freshness import EvidenceFreshnessPolicy
from backend.memory.context_builder import ContextBuilder


def _setup_store(tmp_path):
    db_file = tmp_path / "phase8_isolation.db"
    dm = DatabaseManager(database_url=f"sqlite:///{db_file}")
    store = dm.memory_store
    user = store.get_or_create_user("isolation_buyer")
    conv = store.create_conversation(user["id"], title="Multi-Product Session")
    return dm, store, user, conv


def test_1_product_switch_zero_context_leakage(tmp_path):
    """Laptop Bag (13-inch, Nylon) -> Running Shoes (Daily running, Under $80)."""
    _, store, user, conv = _setup_store(tmp_path)
    builder = ContextBuilder(store)

    # Task A: Laptop Bag
    t_bag = store.create_task(
        conversation_id=conv["id"],
        user_id=user["id"],
        search_query="Laptop Bag",
        category_id="31519",
        category_name="Laptop Cases & Bags",
    )
    store.update_task_state(
        t_bag["id"],
        requirements={"compatible_laptop_size": "13 inch", "material": "Nylon"},
        state_json={"pending_slot": {"field": "type", "question": "Backpack or briefcase?"}},
    )
    store.append_message(conv["id"], "USER", "I want to buy a 13-inch Nylon Laptop Bag", task_id=t_bag["id"])
    store.record_selected_products(
        t_bag["id"],
        [{"itemId": "v1|bag_001|0", "title": "13-inch Nylon Laptop Backpack", "price": {"value": "29.99", "currency": "USD"}}],
    )
    store.record_search_snapshot(
        t_bag["id"],
        query_text="Laptop Bag",
        marketplace_id="EBAY_US",
        category_id="31519",
        aspect_distributions={"Material": {"Nylon": 500}},
        cached_items=[{"itemId": "v1|bag_001|0", "title": "13-inch Nylon Laptop Backpack"}],
    )

    # Switch to Task B: Running Shoes (suspend Task A)
    store.update_task(t_bag["id"], {"status": "PAUSED"})
    t_shoes = store.create_task(
        conversation_id=conv["id"],
        user_id=user["id"],
        search_query="Running Shoes",
        category_id="15709",
        category_name="Athletic Shoes",
    )
    store.update_task_state(
        t_shoes["id"],
        requirements={"intended_use": "daily running"},
        budget=80.0,
    )
    store.append_message(conv["id"], "USER", "Now I want Running Shoes for daily running under $80", task_id=t_shoes["id"])

    # Build ContextBuilder payload for Running Shoes
    shoes_ctx = builder.build(
        user_id=user["id"],
        conversation_id=conv["id"],
        task_id=t_shoes["id"],
        current_message="Under $80",
    ).to_dict()

    assert shoes_ctx["active_task_id"] == t_shoes["id"]
    ctx_blob = str(shoes_ctx).lower()
    # ZERO Laptop Bag context leakage into Running Shoes
    assert "13 inch" not in ctx_blob
    assert "nylon" not in ctx_blob
    assert "bag_001" not in ctx_blob
    assert "laptop" not in ctx_blob
    assert shoes_ctx["selected_products"] == []
    assert all(m["task_id"] == t_shoes["id"] for m in shoes_ctx["recent_messages"])


def test_2_resume_previous_product_restores_clean_state(tmp_path):
    """Suspend Laptop Bag -> work on Running Shoes -> Resume Laptop Bag."""
    _, store, user, conv = _setup_store(tmp_path)
    builder = ContextBuilder(store)

    t_bag = store.create_task(conv["id"], user["id"], search_query="Laptop Bag", category_id="31519", category_name="Laptop Cases & Bags")
    store.update_task_state(t_bag["id"], requirements={"compatible_laptop_size": "13 inch", "material": "Nylon"})
    store.append_message(conv["id"], "USER", "13 inch Nylon laptop bag", task_id=t_bag["id"])
    store.update_task(t_bag["id"], {"status": "PAUSED"})

    t_shoes = store.create_task(conv["id"], user["id"], search_query="Running Shoes", category_id="15709", category_name="Athletic Shoes")
    store.update_task_state(t_shoes["id"], requirements={"intended_use": "daily running"}, budget=80.0)
    store.append_message(conv["id"], "USER", "Running shoes under $80", task_id=t_shoes["id"])
    store.record_selected_products(
        t_shoes["id"],
        [{"itemId": "v1|shoe_99|0", "title": "Nike Pegasus Running Shoes", "price": {"value": "75.00", "currency": "USD"}}],
    )
    store.update_task(t_shoes["id"], {"status": "PAUSED"})

    # Resume Laptop Bag
    store.update_task(t_bag["id"], {"status": "ACTIVE"})
    bag_ctx = builder.build(user["id"], conv["id"], task_id=t_bag["id"], current_message="Go back to Laptop Bag").to_dict()

    assert bag_ctx["active_task_id"] == t_bag["id"]
    bag_reqs = bag_ctx["task_state"].get("requirements") or {
        c.get("requirement_key"): c.get("value")
        for c in (bag_ctx["task_state"].get("constraints") or [])
        if isinstance(c, dict)
    }
    assert bag_reqs.get("compatible_laptop_size") == "13 inch"
    assert bag_reqs.get("material") == "Nylon"
    bag_blob = str(bag_ctx).lower()
    assert "daily running" not in bag_blob
    assert "nike pegasus" not in bag_blob
    assert "shoe_99" not in bag_blob


def test_3_pending_question_preserved_when_new_product_introduced(tmp_path):
    """Laptop Bag has pending_slot -> user introduces Running Shoes -> Laptop Bag pending_slot remains untouched."""
    _, store, user, conv = _setup_store(tmp_path)

    t_bag = store.create_task(conv["id"], user["id"], search_query="Laptop Bag")
    store.update_task_state(
        t_bag["id"],
        requirements={"size": "13 inch"},
        state_json={"pending_slot": {"field": "material", "question": "Which material do you prefer?"}},
    )
    store.update_task(t_bag["id"], {"status": "PAUSED"})

    t_shoes = store.create_task(conv["id"], user["id"], search_query="Running Shoes")
    store.update_task_state(t_shoes["id"], requirements={"color": "Black"})

    # Verify Laptop Bag still has its exact pending_slot and was NOT mutated by Running Shoes answer
    bag_state = store.get_task_state(t_bag["id"])
    shoes_state = store.get_task_state(t_shoes["id"])
    assert bag_state["state_json"]["pending_slot"]["field"] == "material"
    assert "color" not in (bag_state.get("requirements") or {})
    assert "size" not in (shoes_state.get("requirements") or {})
    assert shoes_state["requirements"].get("color") == "Black"


def test_4_three_products_in_one_conversation_fully_isolated(tmp_path):
    """Laptop Bag -> Running Shoes -> Coffee Machine -> Resume Laptop Bag."""
    _, store, user, conv = _setup_store(tmp_path)
    builder = ContextBuilder(store)

    t1 = store.create_task(conv["id"], user["id"], search_query="Laptop Bag", category_id="31519")
    store.update_task_state(t1["id"], requirements={"material": "Nylon"})
    store.append_message(conv["id"], "USER", "Nylon laptop bag", task_id=t1["id"])
    store.record_selected_products(t1["id"], [{"itemId": "v1|p1|0", "title": "Nylon Bag", "price": {"value": "30.00"}}])

    t2 = store.create_task(conv["id"], user["id"], search_query="Running Shoes", category_id="15709")
    store.update_task_state(t2["id"], requirements={"us_shoe_size": "10"})
    store.append_message(conv["id"], "USER", "Size 10 running shoes", task_id=t2["id"])
    store.record_selected_products(t2["id"], [{"itemId": "v1|p2|0", "title": "Size 10 Shoes", "price": {"value": "75.00"}}])

    t3 = store.create_task(conv["id"], user["id"], search_query="Coffee Machine", category_id="38252")
    store.update_task_state(t3["id"], requirements={"type": "Espresso"})
    store.append_message(conv["id"], "USER", "Espresso coffee machine", task_id=t3["id"])
    store.record_selected_products(t3["id"], [{"itemId": "v1|p3|0", "title": "Espresso Maker", "price": {"value": "250.00"}}])

    # Verify each of the 3 tasks builds a strictly isolated context
    for tid, must_have, must_not_have in [
        (t1["id"], "nylon", ("size 10", "espresso")),
        (t2["id"], "size 10", ("nylon", "espresso")),
        (t3["id"], "espresso", ("nylon", "size 10")),
    ]:
        ctx = builder.build(user["id"], conv["id"], task_id=tid, current_message="check").to_dict()
        blob = str(ctx).lower()
        assert must_have in blob
        for forbidden in must_not_have:
            assert forbidden not in blob
        assert len(ctx["selected_products"]) == 1
        assert ctx["selected_products"][0]["task_id"] == tid


def test_5_orchestrator_comparison_slice_strips_foreign_task_data():
    """Even if mixed data is passed in memory, ConversationalOrchestrator strips foreign task rows."""
    mixed_ctx = {
        "active_task_id": "task-bag",
        "recent_messages": [
            {"role": "USER", "content": "Nylon laptop bag", "task_id": "task-bag"},
            {"role": "USER", "content": "Running shoes under $80", "task_id": "task-shoes"},
        ],
        "selected_products": [
            {"item_id": "v1|bag|0", "title": "13in Nylon Bag", "task_id": "task-bag"},
            {"item_id": "v1|shoe|0", "title": "Nike Running Shoe", "task_id": "task-shoes"},
        ],
        "search_evidence": {"task_id": "task-shoes", "items": [{"title": "Nike Running Shoe"}]},
    }
    cmp_slice = ConversationalOrchestrator.slice_for_comparison(mixed_ctx, {"current_task_id": "task-bag"})
    assert len(cmp_slice["selected_products"]) == 1
    assert cmp_slice["selected_products"][0]["item_id"] == "v1|bag|0"
    assert len(cmp_slice["recent_messages"]) == 1
    assert "Nylon" in cmp_slice["recent_messages"][0]["content"]

    adv_slice = ConversationalOrchestrator.slice_for_advisory(mixed_ctx, {"current_task_id": "task-bag"})
    assert adv_slice["search_evidence"] == {}  # foreign task evidence rejected!


def test_6_evidence_freshness_rejects_foreign_task_evidence():
    fp = EvidenceFreshnessPolicy.compute_fingerprint("Laptop Bag", "31519", {})
    ev = {
        "task_id": "task-A",
        "items": [{"itemId": "v1|1|0", "title": "Bag"}],
        "fingerprint": fp,
        "fetched_at": time.time(),
    }
    assert EvidenceFreshnessPolicy.is_evidence_fresh(ev, fp, expected_task_id="task-A") is True
    assert EvidenceFreshnessPolicy.is_evidence_fresh(ev, fp, expected_task_id="task-B") is False
    # Fail-closed: untagged evidence (missing task_id) must be rejected when expected_task_id is required
    untagged_ev = {
        "items": [{"itemId": "v1|1|0", "title": "Bag"}],
        "fingerprint": fp,
        "fetched_at": time.time(),
    }
    assert EvidenceFreshnessPolicy.is_evidence_fresh(untagged_ev, fp, expected_task_id="task-A") is False


def test_7_fail_closed_untagged_items_and_missing_active_task_id(tmp_path):
    """Fail-closed checks: untagged messages/products/evidence rejected; missing active_task_id returns empty context."""
    # 1. Orchestrator rejects untagged messages, products, and search_evidence when active_task_id is set
    untagged_ctx = {
        "active_task_id": "task-shoes",
        "recent_messages": [
            {"role": "USER", "content": "Untagged laptop bag message"},
            {"role": "USER", "content": "Tagged shoes message", "task_id": "task-shoes"},
        ],
        "selected_products": [
            {"item_id": "v1|untagged|0", "title": "Untagged Laptop Bag"},
            {"item_id": "v1|shoe|0", "title": "Tagged Running Shoe", "task_id": "task-shoes"},
        ],
        "search_evidence": {"items": [{"title": "Untagged Laptop Bag"}]},
    }
    cmp_slice = ConversationalOrchestrator.slice_for_comparison(untagged_ctx, {"current_task_id": "task-shoes"})
    assert len(cmp_slice["recent_messages"]) == 1
    assert cmp_slice["recent_messages"][0]["content"] == "Tagged shoes message"
    assert len(cmp_slice["selected_products"]) == 1
    assert cmp_slice["selected_products"][0]["item_id"] == "v1|shoe|0"

    adv_slice = ConversationalOrchestrator.slice_for_advisory(untagged_ctx, {"current_task_id": "task-shoes"})
    assert adv_slice["search_evidence"] == {}

    # 2. ContextBuilder fail-closed when active_task_id is None on a conversation that has tasks
    _, store, user, conv = _setup_store(tmp_path)
    builder = ContextBuilder(store)
    t_bag = store.create_task(conv["id"], user["id"], search_query="Laptop Bag")
    store.append_message(conv["id"], "USER", "Secret Laptop Bag turn", task_id=t_bag["id"])
    # Clear active_task_id on conversation
    with store._connect() as conn:
        conn.execute("UPDATE conversations SET active_task_id = NULL WHERE id = ?", (conv["id"],))
    empty_ctx = builder.build(user["id"], conv["id"], task_id=None, current_message="Hello").to_dict()
    assert empty_ctx["recent_messages"] == []
    assert empty_ctx["summary"] == ""


def test_8_orchestrator_fail_closed_when_active_task_id_is_none():
    """When active_task_id is None, orchestrator must fail-closed and return empty task slices."""
    leaked_ctx = {
        "recent_messages": [{"role": "USER", "content": "13-inch Nylon Laptop Bag", "task_id": "task-bag"}],
        "selected_products": [{"item_id": "v1|bag|0", "title": "13in Nylon Bag", "task_id": "task-bag"}],
        "search_evidence": {"task_id": "task-bag", "items": [{"title": "13in Nylon Bag"}]},
    }
    cmp_slice = ConversationalOrchestrator.slice_for_comparison(leaked_ctx, {})
    assert cmp_slice["recent_messages"] == []
    assert cmp_slice["selected_products"] == []
    adv_slice = ConversationalOrchestrator.slice_for_advisory(leaked_ctx, {})
    assert adv_slice["recent_messages"] == []
    assert adv_slice["search_evidence"] == {}


def test_9_unified_production_env_policy_consistent(monkeypatch):
    """APP_ENV, ENVIRONMENT, and ARTEMIS_ENV must all enforce production mode consistently."""
    from backend.core.env_policy import is_production_env

    for var in ("APP_ENV", "ENVIRONMENT", "ARTEMIS_ENV"):
        monkeypatch.delenv(var, raising=False)
    assert is_production_env() is False

    for var in ("APP_ENV", "ENVIRONMENT", "ARTEMIS_ENV"):
        monkeypatch.setenv(var, "production")
        assert is_production_env() is True
        monkeypatch.delenv(var, raising=False)


def test_10_orchestrator_suppresses_summary_on_multitask_or_missing_task():
    """Fail-closed: orchestrator drops summary if summary_task_id is missing, foreign, or multi-task."""
    # 1. Missing summary_task_id -> rejected even when active_task_id is set
    untagged_summary_ctx = {
        "active_task_id": "task-shoes",
        "summary": "Unscoped conversation summary mentioning Laptop Bag.",
        "recent_messages": [{"role": "USER", "content": "Running shoes", "task_id": "task-shoes"}],
    }
    assert ConversationalOrchestrator.slice_for_interview(untagged_summary_ctx, {"current_task_id": "task-shoes"})["summary"] == ""

    # 2. Foreign summary_task_id -> rejected
    foreign_summary_ctx = {
        "active_task_id": "task-shoes",
        "summary": "Earlier buyer wanted a 13-inch Nylon Laptop Bag.",
        "summary_task_id": "task-bag",
        "recent_messages": [{"role": "USER", "content": "Running shoes", "task_id": "task-shoes"}],
    }
    assert ConversationalOrchestrator.slice_for_interview(foreign_summary_ctx, {"current_task_id": "task-shoes"})["summary"] == ""

    # 3. Matching summary_task_id on single-task context -> allowed
    matched_summary_ctx = {
        "active_task_id": "task-shoes",
        "summary": "Buyer wants daily running shoes under $80.",
        "summary_task_id": "task-shoes",
        "recent_messages": [{"role": "USER", "content": "Running shoes", "task_id": "task-shoes"}],
    }
    assert "running shoes" in ConversationalOrchestrator.slice_for_interview(matched_summary_ctx, {"current_task_id": "task-shoes"})["summary"].lower()

    # 4. Missing active_task_id -> rejected
    no_tid_slice = ConversationalOrchestrator.slice_for_recommendation({"summary": "Old summary"}, {})
    assert no_tid_slice["summary"] == ""
