"""Regression & Architecture Acceptance Tests for Phase 1 (Milestone P1-A):

Covers:
1. Single immutable CanonicalTurn representation
2. Product identity, model numbers (e.g. 'Gen 3'), and spec preservation
3. Refinement routing ('Make it black' -> MODIFY_REQUIREMENTS, not SELECT)
4. Telegraphic product queries without search verbs
5. Multilingual / Roman Urdu refinement routing to prior/current tasks
6. Single idempotent create_shopping_intent() call per new task (no duplicates)
7. Strict task state isolation between separate tasks
8. TurnIntentClassifier.detect_product_category safe status/confidence handling
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest

from artemis.gateway.pipeline import execute_full_pipeline
from artemis.gateway.turn_classifier import TurnIntentClassifier
from artemis.memory.database import db_manager
from backend.conversation.canonical_turn_builder import CanonicalTurnBuilder
from backend.conversation.interpreter import interpret_local, normalize_interpretation
from backend.conversation.multilingual import analyze_multilingual_turn, detect_language
from backend.conversation.policy import TurnPolicy
from backend.conversation.shopping_task_manager import ShoppingTaskManager
from backend.conversation.task_resolver import TaskResolutionAction, TaskResolver
from backend.domain.contracts import (
    CanonicalTurn,
    Operation,
    RequestContext,
)


def test_canonical_turn_single_immutable_representation():
    """Verify CanonicalTurnBuilder builds one frozen CanonicalTurn with full fields."""
    bundle = CanonicalTurnBuilder.build_sync(
        raw_message="I want ThinkPad T14 Gen 3 under $600 with 16GB RAM",
        buyer_id="buyer_p1a_1",
        session_id="sess_p1a_1",
        device_id="dev_1",
        conversation_id="conv_p1a_1",
        active_state={},
        active_task=None,
        existing_tasks=[],
    )
    ct = bundle.canonical_turn
    assert isinstance(ct, CanonicalTurn)
    assert ct.turn_id
    assert ct.buyer_id == "buyer_p1a_1"
    assert ct.conversation_id == "conv_p1a_1"
    assert ct.detected_language == "en"
    assert ct.operation == Operation.NEW_SEARCH
    assert ct.product_identity is not None
    assert "Gen 3" in (ct.product_identity.name or "")
    assert len(ct.requirements) >= 1

    # Frozen contract: downstream stages cannot mutate CanonicalTurn directly
    with pytest.raises(Exception):
        ct.operation = Operation.CLARIFY  # type: ignore[misc]


def test_product_identity_model_and_spec_preservation():
    """Verify model digits, 'with' features, and telegraphic domain modifiers survive extraction."""
    # 1. Numeric generation identifier ("Gen 3") preserved
    obj_tp = TaskResolver._extract_product_objective(
        "ThinkPad T14 Gen 3, 16GB RAM, 512GB SSD, under $600",
        "ThinkPad T14 Gen 3, 16GB RAM, 512GB SSD, under $600",
    )
    assert "3" in (obj_tp["core_product"] or ""), f"Lost '3' from ThinkPad T14 Gen 3: {obj_tp}"
    assert "thinkpad" in (obj_tp["core_product"] or "").lower()

    # 2. "with <feature>" preserved in features rather than silently discarded
    q_cam = "Canon camera with full-frame sensor"
    obj_cam = TaskResolver._extract_product_objective(q_cam, q_cam)
    assert "camera" in (obj_cam["core_product"] or "").lower()
    assert "canon" in (obj_cam["core_product"] or "").lower()
    assert any("full-frame sensor" in f.lower() for f in (obj_cam.get("with_features") or []))
    specs_cam = TaskResolver._extract_simple_specs(q_cam)
    assert any("full-frame sensor" in f.lower() for f in (specs_cam.get("features") or []))

    # 3. Domain qualifier "industrial" preserved in product identity and comma-tail specs retained
    q_pump = "Industrial pump, 50 gpm flow rate, stainless steel"
    obj_pump = TaskResolver._extract_product_objective(q_pump, q_pump)
    assert "industrial" in (obj_pump["core_product"] or "").lower()
    assert "pump" in (obj_pump["core_product"] or "").lower()
    interp_pump = normalize_interpretation(q_pump, interpret_local(q_pump, {}), {})
    assert interp_pump.operation == Operation.NEW_SEARCH

    # 4. Telegraphic query with brand + product noun ("Apple charger")
    q_chg = "Apple charger"
    interp_chg = normalize_interpretation(q_chg, interpret_local(q_chg, {}), {})
    assert interp_chg.operation == Operation.NEW_SEARCH
    assert "charger" in (interp_chg.product_text or "").lower()


def test_make_it_black_refines_existing_task_not_selection():
    """'Make it black' with an active task must route to MODIFY_REQUIREMENTS + patch, never SELECT_EXISTING_LISTING."""
    active_task = {
        "id": "task-jacket-p1a",
        "category_id": "57988",
        "resolved_category_id": "57988",
        "category": "Coats, Jackets & Vests",
        "resolved_category_name": "Coats, Jackets & Vests",
        "search_query": "leather jacket",
        "status": "ACTIVE",
    }
    state = {
        "intent_id": "intent-jacket-1",
        "product_category": "Coats, Jackets & Vests",
        "search_query": "leather jacket",
        "state_version": 1,
        "items": [
            {"itemId": "111", "title": "Men's Brown Leather Jacket"},
            {"itemId": "222", "title": "Men's Tan Leather Jacket"},
        ],
    }

    bundle = CanonicalTurnBuilder.build_sync(
        raw_message="Make it black",
        active_state=state,
        active_task=active_task,
        existing_tasks=[active_task],
    )
    assert bundle.canonical_turn.operation == Operation.MODIFY_REQUIREMENTS
    assert bundle.decision.operation == Operation.MODIFY_REQUIREMENTS
    assert bundle.task_resolution.action in {TaskResolutionAction.CONTINUE_TASK, TaskResolutionAction.UPDATE_INTENT}
    assert bundle.task_resolution.target_task_id == "task-jacket-p1a"
    assert any(c.field == "color" and str(c.value).lower() == "black" for c in bundle.canonical_turn.patch.changes)

    # Genuine ordinal selection must still resolve to SELECT_EXISTING_LISTING
    bundle_sel = CanonicalTurnBuilder.build_sync(
        raw_message="Open the first one",
        active_state=state,
        active_task=active_task,
        existing_tasks=[active_task],
    )
    assert bundle_sel.canonical_turn.operation == Operation.SELECT_EXISTING_LISTING


def test_roman_urdu_previous_and_current_task_refinement():
    """Roman Urdu refinements resolve to the intended task without spawning garbage new tasks."""
    msg_prev = "Pehle wale mein RAM 16GB kar do"
    assert detect_language(msg_prev) == "ur-Latn"
    ml = analyze_multilingual_turn(msg_prev, has_active_task=True, has_paused_tasks=True)
    assert ml.is_non_english is True
    assert ml.refers_to_previous_task is True
    assert ml.is_refinement_command is True
    assert "16gb" in ml.cleaned_spec_text.lower()

    paused_laptop = {
        "id": "task-laptop-1",
        "category_id": "177",
        "resolved_category_id": "177",
        "category": "PC Laptops & Netbooks",
        "resolved_category_name": "PC Laptops & Netbooks",
        "search_query": "HP EliteBook laptop",
        "status": "PAUSED",
    }
    active_shoes = {
        "id": "task-shoes-2",
        "category_id": "15709",
        "resolved_category_id": "15709",
        "category": "Athletic Shoes",
        "resolved_category_name": "Athletic Shoes",
        "search_query": "running shoes",
        "status": "ACTIVE",
    }

    bundle = CanonicalTurnBuilder.build_sync(
        raw_message=msg_prev,
        active_state={
            "intent_id": "intent-shoes-2",
            "search_query": "running shoes",
            "product_category": "Athletic Shoes",
            "state_version": 1,
        },
        active_task=active_shoes,
        existing_tasks=[paused_laptop, active_shoes],
    )
    ct = bundle.canonical_turn
    assert ct.detected_language == "ur-Latn"
    assert ct.operation == Operation.MODIFY_REQUIREMENTS
    assert ct.topic_relation == "restore"
    assert "previous_task" in ct.references
    assert bundle.task_resolution.action == TaskResolutionAction.RESTORE_TASK
    assert bundle.task_resolution.target_task_id == "task-laptop-1"
    assert bundle.task_resolution.extracted_requirements.get("ram") == "16GB"
    assert any(c.field == "ram" and str(c.value).upper() == "16GB" for c in ct.patch.changes)

    # Also test current-task Roman Urdu refinement
    msg_curr = "Is mein RAM 32GB kar do"
    res_curr = TaskResolver.resolve(msg_curr, active_task=paused_laptop, existing_tasks=[paused_laptop])
    assert res_curr.action == TaskResolutionAction.CONTINUE_TASK
    assert res_curr.target_task_id == "task-laptop-1"
    assert res_curr.extracted_requirements.get("ram") == "32GB"


def test_turn_classifier_detect_product_category_safe():
    """detect_product_category handles CategoryResolver string status without TypeError."""
    assert TurnIntentClassifier.detect_product_category("Make it black") is None
    assert TurnIntentClassifier.detect_product_category("Pehle wale mein RAM 16GB kar do") is None
    assert TurnIntentClassifier.detect_product_category("view cart") is None

    laptop_cat = TurnIntentClassifier.detect_product_category("ThinkPad T14 laptop")
    assert laptop_cat is None or isinstance(laptop_cat, str)


@pytest.mark.asyncio
async def test_single_intent_creation_and_task_state_isolation():
    """New search creates exactly ONE shopping intent; switching tasks cleanly isolates prior constraints."""
    from artemis.ebay.client import ebay_client

    session_id = f"test_p1a_iso_{uuid.uuid4().hex[:8]}"
    sample_res = {
        "total": 1,
        "items": [
            {
                "itemId": "v1|900001|0",
                "title": "Lenovo ThinkPad T14 Gen 3 16GB RAM 512GB SSD",
                "price": {"value": "520.00", "currency": "USD"},
                "condition": "Refurbished",
                "conditionId": "2500",
                "categories": [{"categoryId": "177", "categoryName": "PC Laptops & Netbooks"}],
                "buyingOptions": ["FIXED_PRICE"],
            }
        ],
        "unconfirmed_items": [],
        "rejected_items": [],
        "is_live_api": True,
        "api_error": None,
        "warnings": [],
        "params": {"q": "ThinkPad T14 Gen 3", "limit": 50, "offset": 0},
    }

    orig_create = db_manager.create_shopping_intent
    create_calls = []

    def _spy_create(*args, **kwargs):
        create_calls.append(kwargs.get("target_query") or (args[2] if len(args) > 2 else ""))
        return orig_create(*args, **kwargs)

    with patch.object(db_manager, "create_shopping_intent", side_effect=_spy_create), \
         patch.object(ebay_client, "search", new_callable=AsyncMock) as mock_search:
        mock_search.return_value = sample_res

        t1 = await execute_full_pipeline(
            "ThinkPad T14 Gen 3 under $600 with 16GB RAM and 512GB SSD in refurbished condition",
            session_id=session_id,
        )
        assert len(create_calls) == 1, f"Expected exactly 1 intent creation on turn 1, got {len(create_calls)}: {create_calls}"
        assert t1["constraints"].get("canonical_turn", {}).get("operation") in {"NEW_SEARCH"}

        # Switch to completely different product task: running shoes
        mock_search.return_value = {
            **sample_res,
            "items": [
                {
                    "itemId": "v1|900002|0",
                    "title": "Nike Running Shoes Men Size 10",
                    "price": {"value": "85.00", "currency": "USD"},
                    "condition": "New",
                    "conditionId": "1000",
                    "categories": [{"categoryId": "15709", "categoryName": "Athletic Shoes"}],
                    "buyingOptions": ["FIXED_PRICE"],
                }
            ],
        }
        t2 = await execute_full_pipeline(
            "Now find me Nike running shoes under $120",
            session_id=session_id,
        )
        assert len(create_calls) == 2, f"Expected 1 new intent creation for turn 2 (total 2), got {len(create_calls)}"
        c2 = t2.get("constraints") or {}
        asp2 = c2.get("aspect_filters") or {}
        assert "RAM Size" not in asp2
        assert c2.get("price_max") != 600.0
        assert "thinkpad" not in str(c2.get("search_query") or "").lower()
