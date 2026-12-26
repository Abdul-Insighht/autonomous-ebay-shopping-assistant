"""Phase 1 P0 Data, State, Normalization & Instrumentation Regression Tests."""

import json
import pytest

from artemis.gateway.pipeline import _build_consultative_interview_speech
from backend.conversation.adaptive_interview import (
    AdaptiveQuestionSelector,
    AttributeProvenance,
    AttributeTier,
    DiscoveredAttribute,
)
from backend.conversation.task_resolver import TaskResolver
from backend.observability.turn_timer import TurnTimer


def test_list_material_normalization_never_emits_brackets():
    attr = DiscoveredAttribute(
        key="compatibility",
        label="Compatibility",
        tier=AttributeTier.HIGH_VALUE,
        provenance=AttributeProvenance.VERIFIED_TAXONOMY,
        verified_by_taxonomy=True,
        reason="compatibility aspect",
        taxonomy_aspect_name="Compatible Product Line",
        options=["For Apple MacBook", "For Apple MacBook Air"],
    )
    ctx = {
        "product": "Laptop Bag",
        "known": {"material": ["Nylon"]},
    }
    q = AdaptiveQuestionSelector._compose_question(ctx, [attr])
    assert "['nylon']" not in q.lower()
    assert "nylon laptop bag" in q.lower()
    assert "vehicle, or system" not in q.lower()
    assert "compatible product line" in q.lower()
    assert "For Apple MacBook" in q


def test_consultative_speech_matches_slot_aspect_name():
    active_state = {
        "product": "Laptop Bag",
        "price_max": 50,
        "intended_use": "commuting",
        "pending_slot": {
            "field": "compatibility",
            "label": "compatibility",
            "aspect_name": "Compatible Product Line",
        },
        "search_evidence": {
            "aspect_distributions": {
                "Compatible Product Line": {
                    "For Apple MacBook": 73490,
                    "For Apple MacBook Air": 73099,
                    "For Acer Aspire": 5942,
                }
            }
        },
    }
    speech = _build_consultative_interview_speech(
        active_state,
        fallback_question="Which specific model should this fit?",
    )
    assert "For Apple MacBook" in speech
    assert "compatible product line" in speech.lower()


def test_intended_use_not_overwritten_by_material_or_size_slot_answer():
    active_task = {
        "id": "task-test-1",
        "search_query": "Laptop Bag",
        "pending_slot": {"field": "material", "aspect_name": "Material"},
    }
    specs_mat = TaskResolver._extract_simple_specs("Nylon", is_continuation=True, active_task=active_task)
    assert "intended_use" not in specs_mat

    active_task_size = {
        "id": "task-test-1",
        "search_query": "Laptop Bag",
        "pending_slot": {"field": "size", "aspect_name": "Compatible Laptop Size"},
    }
    specs_size = TaskResolver._extract_simple_specs("13 in Laptop", is_continuation=True, active_task=active_task_size)
    assert "intended_use" not in specs_size

    # Explicit purpose statement should still be extracted
    specs_purpose = TaskResolver._extract_simple_specs("mainly for daily commuting", is_continuation=True, active_task=active_task)
    assert specs_purpose.get("intended_use") == "daily commuting"


def test_idempotent_message_deduplication(tmp_path):
    from artemis.memory.database import DatabaseManager

    db_file = tmp_path / "test_idemp.db"
    dm = DatabaseManager(database_url=f"sqlite:///{db_file}")
    user = dm.memory_store.get_or_create_user("buyer-1")
    conv = dm.memory_store.create_conversation(user["id"], title="Test")

    m1 = dm.memory_store.append_message(
        conversation_id=conv["id"],
        role="USER",
        content="I want to buy Laptop Bag",
        message_type="TEXT",
        idempotency_key="turn-abc:USER",
    )
    m2 = dm.memory_store.append_message(
        conversation_id=conv["id"],
        role="USER",
        content="I want to buy Laptop Bag",
        message_type="NEW_INTENT",
        metadata={"intent_type": "NEW_INTENT"},
        idempotency_key="turn-abc:USER",
    )
    assert m1["id"] == m2["id"]
    msgs = dm.memory_store.get_recent_messages(conv["id"], limit=10)
    assert len(msgs) == 1
    meta = json.loads(msgs[0]["metadata_json"])
    assert meta["intent_type"] == "NEW_INTENT"


def test_turn_timer_records_stages():
    timer = TurnTimer(turn_id="turn-xyz")
    with timer.stage("db_read"):
        pass
    timer.record("llm", 123.45)
    timer.set_meta("db_dialect", "postgresql")
    summary = timer.summary()
    assert summary["turn_id"] == "turn-xyz"
    assert "db_read" in summary["stages_ms"]
    assert summary["stages_ms"]["llm"] == 123.45
    assert summary["meta"]["db_dialect"] == "postgresql"
    assert summary["total_ms"] >= 0.0
