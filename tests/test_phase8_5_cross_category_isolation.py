"""
Phase 8.5 — Universal Cross-Category Intent & Context Isolation Regression Tests (A through I).

Exercises the real interpreter -> CanonicalTurnBuilder -> TaskResolver -> ShoppingTaskManager -> pipeline
and CatalogIntelligenceService path with zero hardcoded category shortcuts.
"""

from unittest.mock import AsyncMock, patch
import pytest

from backend.conversation.interpreter import interpret_local
from backend.conversation.canonical_turn_builder import CanonicalTurnBuilder
from backend.conversation.task_resolver import TaskResolver, TaskResolutionAction
from backend.conversation.shopping_task_manager import ShoppingTaskManager
from backend.domain.contracts import Operation
from backend.memory.store import get_store
from backend.ebay.catalog_intelligence import CatalogIntelligence


def _make_active_ac_context():
    active_state = {
        "product": "GREE Air Conditioner",
        "product_category": "Air Conditioners",
        "category_id": "185111",
        "category_path": ["Home & Garden", "Home Improvement", "Heating, Cooling & Air", "Air Conditioners"],
        "search_query": "GREE air conditioner",
        "brand": "GREE",
        "pending_slot": {"field": "use_case", "slot_type": "purpose"},
        "workflow_status": "AWAITING_USER_ANSWER",
    }
    active_task = {
        "id": "task-gree-ac-1",
        "category": "Air Conditioners",
        "resolved_category_id": "185111",
        "resolved_category_name": "Air Conditioners",
        "search_query": "GREE air conditioner",
        "status": "ACTIVE",
        "pending_slot": {"field": "use_case", "slot_type": "purpose"},
    }
    return active_state, active_task


def test_p85_a_gree_ac_to_clothes_iron_creates_isolated_new_task():
    """A. Active GREE AC waiting for interview answer -> 'I want to buy Iron for iron my clothes' -> new Iron task."""
    active_state, active_task = _make_active_ac_context()
    q = "I want to buy Iron for iron my clothes"

    # 1. Interpreter must NOT classify as ANSWER_SLOT
    interp = interpret_local(q, active_state)
    assert interp.operation != Operation.ANSWER_SLOT

    # 2. Full CanonicalTurnBuilder (interpreter + TaskResolver + TurnPolicy)
    bundle = CanonicalTurnBuilder.build_sync(
        raw_message=q,
        buyer_id="p85_user_a",
        session_id="p85_sess_a",
        active_state=active_state,
        active_task=active_task,
        existing_tasks=[active_task],
        pending_slot=active_state["pending_slot"],
    )
    assert bundle.task_resolution.action == TaskResolutionAction.CREATE_TASK
    assert bundle.task_resolution.should_pause_current is True
    assert bundle.canonical_turn.product_identity is not None
    assert "iron" in str(bundle.canonical_turn.product_identity.name or "").lower()
    # Zero GREE brand inheritance & zero Air Conditioner category inheritance
    assert str(bundle.canonical_turn.product_identity.brand or "").lower() != "gree"
    assert bundle.canonical_turn.category.id != "185111"
    assert "air conditioner" not in str(bundle.canonical_turn.category.name or "").lower()
    assert bundle.canonical_turn.category.path == ()
    assert "iron my clothes" in str(bundle.task_resolution.intended_use or "").lower()


def test_p85_b_laptop_to_clothes_iron_creates_independent_task():
    """B. Laptop task awaiting intended-use clarification -> 'I want to buy an electric iron for my clothes' -> new task."""
    laptop_state = {
        "product": "HP EliteBook Laptop",
        "product_category": "PC Laptops & Netbooks",
        "category_id": "177",
        "search_query": "HP EliteBook laptop",
        "brand": "HP",
        "pending_slot": {"field": "use_case", "slot_type": "purpose"},
    }
    laptop_task = {
        "id": "task-laptop-1",
        "category": "PC Laptops & Netbooks",
        "resolved_category_id": "177",
        "resolved_category_name": "PC Laptops & Netbooks",
        "search_query": "HP EliteBook laptop",
        "status": "ACTIVE",
        "pending_slot": {"field": "use_case", "slot_type": "purpose"},
    }
    q = "I want to buy an electric iron for my clothes"
    interp = interpret_local(q, laptop_state)
    assert interp.operation != Operation.ANSWER_SLOT

    bundle = CanonicalTurnBuilder.build_sync(
        raw_message=q,
        buyer_id="p85_user_b",
        session_id="p85_sess_b",
        active_state=laptop_state,
        active_task=laptop_task,
        existing_tasks=[laptop_task],
        pending_slot=laptop_state["pending_slot"],
    )
    assert bundle.task_resolution.action == TaskResolutionAction.CREATE_TASK
    assert bundle.canonical_turn.category.id != "177"
    assert str(bundle.canonical_turn.product_identity.brand or "").lower() != "hp"


def test_p85_c_same_product_with_intended_use_continues_task():
    """C. Active Iron task -> 'I need it for ironing my clothes' -> continues Iron task (does NOT create another)."""
    iron_state = {
        "product": "Electric Iron",
        "product_category": "Irons",
        "category_id": "43513",
        "search_query": "electric iron",
        "pending_slot": {"field": "use_case", "slot_type": "purpose"},
    }
    iron_task = {
        "id": "task-iron-1",
        "category": "Irons",
        "resolved_category_id": "43513",
        "resolved_category_name": "Irons",
        "search_query": "electric iron",
        "status": "ACTIVE",
        "pending_slot": {"field": "use_case", "slot_type": "purpose"},
    }
    q = "I need it for ironing my clothes"
    interp = interpret_local(q, iron_state)
    assert interp.operation == Operation.ANSWER_SLOT

    bundle = CanonicalTurnBuilder.build_sync(
        raw_message=q,
        buyer_id="p85_user_c",
        session_id="p85_sess_c",
        active_state=iron_state,
        active_task=iron_task,
        existing_tasks=[iron_task],
        pending_slot=iron_state["pending_slot"],
    )
    assert bundle.task_resolution.action != TaskResolutionAction.CREATE_TASK
    assert bundle.canonical_turn.category.id == "43513"


def test_p85_d_same_product_with_new_spec_refines_task():
    """D. Active Iron task -> 'I want a steam iron' -> refines/continues Iron task."""
    iron_state = {
        "product": "Iron",
        "product_category": "Irons",
        "category_id": "43513",
        "search_query": "iron",
    }
    iron_task = {
        "id": "task-iron-2",
        "category": "Irons",
        "resolved_category_id": "43513",
        "resolved_category_name": "Irons",
        "search_query": "iron",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve("I want a steam iron", active_task=iron_task, existing_tasks=[iron_task])
    assert res.action == TaskResolutionAction.CONTINUE_TASK


def test_p85_e_new_product_with_purpose_creates_washing_machine_task():
    """E. Active GREE AC task -> 'I need a washing machine for my home' -> creates new washing-machine task."""
    active_state, active_task = _make_active_ac_context()
    q = "I need a washing machine for my home"
    interp = interpret_local(q, active_state)
    assert interp.operation != Operation.ANSWER_SLOT

    bundle = CanonicalTurnBuilder.build_sync(
        raw_message=q,
        buyer_id="p85_user_e",
        session_id="p85_sess_e",
        active_state=active_state,
        active_task=active_task,
        existing_tasks=[active_task],
        pending_slot=active_state["pending_slot"],
    )
    assert bundle.task_resolution.action == TaskResolutionAction.CREATE_TASK
    assert "washing machine" in str(bundle.canonical_turn.product_identity.name or "").lower()
    assert str(bundle.canonical_turn.product_identity.brand or "").lower() != "gree"


def test_p85_f_brand_isolation_on_unbranded_switch():
    """F. GREE AC -> switch to unbranded clothes iron -> GREE never appears in Iron brand constraints or identity."""
    active_state, active_task = _make_active_ac_context()
    bundle = CanonicalTurnBuilder.build_sync(
        raw_message="I want to buy a clothes iron",
        buyer_id="p85_user_f",
        session_id="p85_sess_f",
        active_state=active_state,
        active_task=active_task,
        existing_tasks=[active_task],
        pending_slot=active_state["pending_slot"],
    )
    assert bundle.task_resolution.action == TaskResolutionAction.CREATE_TASK
    assert bundle.canonical_turn.product_identity is not None
    assert bundle.canonical_turn.product_identity.brand is None
    assert (bundle.task_resolution.extracted_requirements or {}).get("brand") is None


def test_p85_g_category_and_catalog_isolation_rejects_irrelevant_author_aspect():
    """G. CatalogIntelligence.top_guiding_aspects() must reject irrelevant media aspects like 'Author' for non-book categories."""
    intel = CatalogIntelligence(
        category_id="43513",
        category_name="Irons",
        query="electric iron",
        marketplace_id="EBAY_US",
        taxonomy_aspects=[
            {"localizedAspectName": "Type", "aspectConstraint": {"aspectUsage": "RECOMMENDED"}, "aspectValues": [{"localizedValue": "Steam Iron"}, {"localizedValue": "Dry Iron"}]},
            {"localizedAspectName": "Author", "aspectConstraint": {"aspectUsage": "RECOMMENDED"}, "aspectValues": [{"localizedValue": "50 Cent"}]},
            {"localizedAspectName": "Power", "aspectConstraint": {"aspectUsage": "RECOMMENDED"}, "aspectValues": [{"localizedValue": "1800 W"}]},
        ],
    )
    guiding = intel.top_guiding_aspects(max_aspects=4)
    names = {g["name"].lower() for g in guiding}
    assert "author" not in names


def test_p85_h_genuine_clarification_answer_continues_same_task_and_preserves_brand():
    """H. Genuine clarification answer 'Split inverter' on pending GREE AC task continues same task & preserves GREE."""
    active_state, active_task = _make_active_ac_context()
    active_state["pending_slot"] = {"field": "subtype", "slot_type": "clarification"}
    active_task["pending_slot"] = {"field": "subtype", "slot_type": "clarification"}

    q = "Split inverter"
    interp = interpret_local(q, active_state)
    assert interp.operation in {Operation.ANSWER_SLOT, Operation.MODIFY_REQUIREMENTS}

    bundle = CanonicalTurnBuilder.build_sync(
        raw_message=q,
        buyer_id="p85_user_h",
        session_id="p85_sess_h",
        active_state=active_state,
        active_task=active_task,
        existing_tasks=[active_task],
        pending_slot=active_state["pending_slot"],
    )
    assert bundle.task_resolution.action != TaskResolutionAction.CREATE_TASK
    assert str(bundle.canonical_turn.product_identity.brand or "").upper() == "GREE"


def test_p85_i_cross_task_restoration_gree_ac_to_iron_and_back():
    """I. Create GREE AC -> switch to Iron -> explicitly return to GREE AC restores original GREE task."""
    store = get_store()
    u = store.get_or_create_user("p85_restore_user")
    conv = store.create_conversation(u["id"])
    mgr = ShoppingTaskManager(store)

    t_ac = mgr.handle_turn(conv["id"], u["id"], "I want to buy a GREE air conditioner under $900")
    ac_id = t_ac.task_id
    assert ac_id is not None

    t_iron = mgr.handle_turn(conv["id"], u["id"], "I want to buy Iron for iron my clothes")
    iron_id = t_iron.task_id
    assert iron_id is not None
    assert iron_id != ac_id

    t_back = mgr.handle_turn(conv["id"], u["id"], "go back to the air conditioner search")
    assert t_back.task_id == ac_id
