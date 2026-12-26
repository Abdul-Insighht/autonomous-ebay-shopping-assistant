"""
Automated Regression Test Suite: Conversational Task Identity & Memory Isolation.
Verifies all 10 industrial scenarios and context isolation safeguards from the
Unified Task Isolation Master Plan.
"""

import pytest
import asyncio
from backend.conversation.task_resolver import TaskResolver, TaskResolutionAction
from backend.memory.store import get_store
from backend.memory.context_builder import ContextBuilder
from artemis.ai.llm_interview_generator import LLMInterviewGenerator
from backend.conversation.adaptive_interview import (
    InterviewReadinessGate,
    InterviewOutcome,
    DynamicAttributeDiscoverer,
    AdaptiveQuestionSelector,
    AttributeTier,
    is_taxonomy_noise_aspect,
    _normalize_key,
)
from backend.conversation.guidance import get_aspect_inquiry_guidance


def test_scenario_1_umbrella_to_jacket():
    """Scenario 1: Category change with overlapping attributes (leather/brown) must CREATE new task."""
    active_umbrella = {
        "id": "task-umbrella",
        "category_id": "180998",
        "resolved_category_id": "180998",
        "category": "Umbrellas",
        "resolved_category_name": "Umbrellas",
        "search_query": "brown leather umbrella",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "I want Vintage leather jacket brown size L under $150 pre-owned",
        active_task=active_umbrella,
        existing_tasks=[active_umbrella],
    )
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert any(term in (res.category_name or "").lower() for term in ("jacket", "coat", "apparel"))


def test_scenario_2_same_brand_distinct_product():
    """Scenario 2: Same brand (Sony) with different canonical head nouns must CREATE new task."""
    active_phone = {
        "id": "task-phone",
        "category_id": "9355",
        "resolved_category_id": "9355",
        "category": "Cell Phones & Smartphones",
        "resolved_category_name": "Cell Phones & Smartphones",
        "search_query": "Sony phone",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "Buy Sony headphones",
        active_task=active_phone,
        existing_tasks=[active_phone],
    )
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert "headphone" in (res.category_name or "").lower()


def test_scenario_3_pure_attribute_refinement():
    """Scenario 3: Color refinement on existing product must CONTINUE active task."""
    active_jacket = {
        "id": "task-jacket",
        "category_id": "57988",
        "resolved_category_id": "57988",
        "category": "Coats, Jackets & Vests",
        "resolved_category_name": "Coats, Jackets & Vests",
        "search_query": "leather jacket",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "Make it black",
        active_task=active_jacket,
        existing_tasks=[active_jacket],
    )
    assert res.action in (TaskResolutionAction.CONTINUE_TASK, TaskResolutionAction.UPDATE_INTENT)
    assert res.target_task_id == "task-jacket"


def test_scenario_4_budget_refinement():
    """Scenario 4: Budget constraint on existing product must CONTINUE active task."""
    active_laptop = {
        "id": "task-laptop",
        "category_id": "177",
        "resolved_category_id": "177",
        "category": "PC Laptops & Netbooks",
        "resolved_category_name": "PC Laptops & Netbooks",
        "search_query": "HP laptop",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "Under $500",
        active_task=active_laptop,
        existing_tasks=[active_laptop],
    )
    assert res.action in (TaskResolutionAction.CONTINUE_TASK, TaskResolutionAction.UPDATE_INTENT)
    assert res.target_task_id == "task-laptop"


def test_scenario_5_additive_distinct_product():
    """Scenario 5: Additive clause ('also need') with new product must CREATE new task."""
    active_camera = {
        "id": "task-camera",
        "category_id": "625",
        "resolved_category_id": "625",
        "category": "Digital Cameras",
        "resolved_category_name": "Digital Cameras",
        "search_query": "camera",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "I also need running shoes",
        active_task=active_camera,
        existing_tasks=[active_camera],
    )
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert "shoe" in (res.category_name or "").lower()


def test_scenario_6_same_product_alternative():
    """Scenario 6: In-category alternative request ('Find another phone') must CONTINUE active task."""
    active_phone = {
        "id": "task-phone",
        "category_id": "9355",
        "resolved_category_id": "9355",
        "category": "Cell Phones & Smartphones",
        "resolved_category_name": "Cell Phones & Smartphones",
        "search_query": "iPhone 13 Pro",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "Find another phone under $500",
        active_task=active_phone,
        existing_tasks=[active_phone],
    )
    assert res.action in (TaskResolutionAction.CONTINUE_TASK, TaskResolutionAction.UPDATE_INTENT)
    assert res.target_task_id == "task-phone"


def test_scenario_7_explicit_restore_previous_task():
    """Scenario 7: Explicit resume ('Back to my umbrella search') must RESTORE paused task."""
    paused_umbrella = {
        "id": "task-umbrella",
        "category_id": "180998",
        "resolved_category_id": "180998",
        "category": "Umbrellas",
        "resolved_category_name": "Umbrellas",
        "search_query": "umbrella",
        "status": "PAUSED",
    }
    active_jacket = {
        "id": "task-jacket",
        "category_id": "57988",
        "resolved_category_id": "57988",
        "category": "Coats, Jackets & Vests",
        "resolved_category_name": "Coats, Jackets & Vests",
        "search_query": "leather jacket",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "Back to my umbrella search",
        active_task=active_jacket,
        existing_tasks=[paused_umbrella, active_jacket],
    )
    assert res.action == TaskResolutionAction.RESTORE_TASK
    assert res.target_task_id == "task-umbrella"


def test_scenario_8_alternative_inquiry_clause():
    """Scenario 8: Alternative clause ('What about a smartwatch?') must CREATE new task."""
    active_laptop = {
        "id": "task-laptop",
        "category_id": "177",
        "resolved_category_id": "177",
        "category": "PC Laptops & Netbooks",
        "resolved_category_name": "PC Laptops & Netbooks",
        "search_query": "ThinkPad T14",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "What about a smartwatch?",
        active_task=active_laptop,
        existing_tasks=[active_laptop],
    )
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert any(k in (res.category_name or "").lower() for k in ("smartwatch", "smart watches", "smart watch")) or res.category_id == "178893"


def test_scenario_9_size_refinement():
    """Scenario 9: Size constraint refinement ('Size XL instead') must CONTINUE active task."""
    active_jacket = {
        "id": "task-jacket",
        "category_id": "57988",
        "resolved_category_id": "57988",
        "category": "Coats, Jackets & Vests",
        "resolved_category_name": "Coats, Jackets & Vests",
        "search_query": "leather jacket",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "Size XL instead",
        active_task=active_jacket,
        existing_tasks=[active_jacket],
    )
    assert res.action in (TaskResolutionAction.CONTINUE_TASK, TaskResolutionAction.UPDATE_INTENT)
    assert res.target_task_id == "task-jacket"


def test_scenario_10_unrelated_category_purchase():
    """Scenario 10: Buying an unrelated product must CREATE new task, never upgrade active task."""
    active_headphones = {
        "id": "task-headphones",
        "category_id": "112529",
        "resolved_category_id": "112529",
        "category": "Headphones & Earbuds",
        "resolved_category_name": "Headphones & Earbuds",
        "search_query": "Sony headphones",
        "status": "ACTIVE",
    }
    res = TaskResolver.resolve(
        "Buy a refrigerator",
        active_task=active_headphones,
        existing_tasks=[active_headphones],
    )
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert "refrigerator" in (res.category_name or "").lower()


def test_scenario_11_context_builder_memory_isolation():
    """Scenario 11: ContextBuilder must isolate messages and sanitize summary for fresh tasks."""
    store = get_store()
    user_rec = store.get_or_create_user("test-user-isolation")
    uid = user_rec["id"]
    conv = store.create_conversation(uid)
    conv_id = conv["id"]

    # 1. Create an Umbrella Task and record a message
    t1 = store.create_task(
        conversation_id=conv_id,
        user_id=uid,
        category_name="Umbrellas",
        search_query="brown leather umbrella",
    )
    store.append_message(
        conversation_id=conv_id,
        role="user",
        content="I want a brown leather umbrella",
        task_id=t1["id"],
    )
    store.append_message(
        conversation_id=conv_id,
        role="assistant",
        content="What style or theme are you looking for in a brown leather umbrella?",
        task_id=t1["id"],
    )
    store.build_rolling_summary(conv_id)

    # 2. Create a new Jacket Task
    t2 = store.create_task(
        conversation_id=conv_id,
        user_id=uid,
        category_name="Coats, Jackets & Vests",
        search_query="Vintage leather jacket",
        pause_other_tasks=True,
    )

    # 3. Build context for the new Jacket Task
    builder = ContextBuilder(store=store)
    ctx = builder.build(
        user_id=uid,
        conversation_id=conv_id,
        task_id=t2["id"],
        current_message="I want Vintage leather jacket brown size L under $150 pre-owned",
    )

    # Verify: recent messages for new task must NOT contain umbrella messages
    assert len(ctx.recent_messages) == 0

    # Verify: summary must NOT leak umbrella conversation to jacket task
    assert "umbrella" not in ctx.summary.lower()


def test_scenario_12_llm_interview_cross_task_guard():
    """Scenario 12: Question validator rejects any question referencing paused products."""
    known = {"size": "L", "material": "leather"}
    paused = ["umbrella"]

    # A question mentioning the paused product "umbrella" must be rejected
    contaminated_q = "What style or theme are you looking for in a brown leather umbrella?"
    assert not LLMInterviewGenerator._is_valid_generated_question(
        contaminated_q,
        known=known,
        product="leather jacket",
        paused_products=paused,
    )

    # A valid question for the active product must be accepted
    clean_q = "What style of leather jacket do you prefer, such as a bomber, biker, or blazer cut?"
    assert LLMInterviewGenerator._is_valid_generated_question(
        clean_q,
        known=known,
        product="leather jacket",
        paused_products=paused,
    )


def test_scenario_13_direct_noun_phrase_while_awaiting_interview_jacket_to_shoes():
    """Scenario 13: Direct noun phrase without search verbs (jacket -> shoes) while awaiting interview must CREATE new task."""
    import json
    active_jacket = {
        "id": "task-jacket",
        "category_id": "11450",
        "resolved_category_id": "11450",
        "category": "Coats, Jackets & Vests",
        "resolved_category_name": "Coats, Jackets & Vests",
        "search_query": "Vintage leather jacket",
        "status": "ACTIVE",
        "state_json": json.dumps({
            "workflow_status": "AWAITING_USER_ANSWER",
            "pending_question": "What department are you shopping for?",
            "known_preferences": {"material": "leather", "size": "L", "color": "brown"}
        }),
    }

    res = TaskResolver.resolve(
        "Brown leather trail running shoes under $120",
        active_task=active_jacket,
        existing_tasks=[active_jacket],
    )

    assert res.action == TaskResolutionAction.CREATE_TASK
    assert any(term in (res.category_name or "").lower() for term in ("shoe", "shoes", "running", "footwear"))
    assert "jacket" not in (res.category_name or "").lower()
    assert res.extracted_budget == 120.0 or res.budget_max == 120.0
    assert not (res.search_query or "").strip().endswith("under")


def test_scenario_14_fully_specified_hardware_zero_interrogation():
    """Scenario 14: Fully-specified hardware query (ThinkPad T14) triggers search ready with zero clarification questions."""
    query = "ThinkPad T14 Gen 3 under $600 with 16GB RAM and 512GB SSD in refurbished condition"
    res = TaskResolver.resolve(query, active_task=None, existing_tasks=[])
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert any(w in (res.category_name or "").lower() for w in ("laptop", "netbook", "computer", "thinkpad"))

    dec = InterviewReadinessGate.evaluate(query, active_state={"category": res.category_name, "product": "ThinkPad T14"})
    assert dec.outcome == InterviewOutcome.NO_INTERVIEW, f"Expected NO_INTERVIEW, got {dec.outcome}"
    assert dec.interview_needed is False
    assert dec.next_question is None


def test_scenario_15_consultative_query_retains_laptop_and_guidance():
    """Scenario 15: Mid-utterance consultative query ('Portalble which brand is best') retains laptop task and anchors guidance."""
    active_laptop = {
        "id": "task-laptop-1",
        "category_id": "177",
        "resolved_category_id": "177",
        "category": "PC Laptops & Netbooks",
        "resolved_category_name": "PC Laptops & Netbooks",
        "search_query": "Laptop",
        "status": "ACTIVE",
    }
    query = "Portalble which brand is best"
    res = TaskResolver.resolve(query, active_task=active_laptop, existing_tasks=[active_laptop])
    assert res.action == TaskResolutionAction.CONTINUE_TASK
    assert res.target_task_id == "task-laptop-1"
    assert "cards" not in (res.category_name or "").lower()

    guidance = get_aspect_inquiry_guidance(query, {"current_task_state": active_laptop})
    assert "Portalble Which" not in guidance["speech_response"]
    assert "portable laptops" in guidance["speech_response"].lower()


def test_scenario_16_dimension_and_format_noise_quarantine():
    """Scenario 16: Catalog metadata and seller packaging aspects (Item Height, Package Depth, Format) are quarantined."""
    assert is_taxonomy_noise_aspect("Item Height") is True
    assert is_taxonomy_noise_aspect("item width") is True
    assert is_taxonomy_noise_aspect("Package Depth") is True
    assert is_taxonomy_noise_aspect("Format") is True
    assert _normalize_key("Item Height") == "dimensions"
    assert _normalize_key("Package Depth") == "dimensions"

    ctx, attributes = DynamicAttributeDiscoverer.discover(
        query="laptop",
        active_state={"category": "PC Laptops & Netbooks", "category_id": "177"},
        taxonomy_aspects=[{"localizedAspectName": "Item Height", "aspectConstraint": {"aspectUsage": "RECOMMENDED"}}]
    )
    height_attrs = [a for a in attributes if a.key == "dimensions" or a.label == "Item Height" or a.taxonomy_aspect_name == "Item Height"]
    for a in height_attrs:
        assert a.tier == AttributeTier.IRRELEVANT or a.tier == AttributeTier.OPTIONAL
        assert a.impact_score <= 0.35


def test_scenario_17_software_workload_grounding_and_clause_dedup():
    """Scenario 17: Software suites (Microsoft Office, Excel) do not usurp hardware brand; duplicate purpose clauses suppressed."""
    active_laptop = {
        "id": "task-laptop-1",
        "category_id": "177",
        "resolved_category_id": "177",
        "category": "PC Laptops & Netbooks",
    }
    text = "for using microsoft office for making daily report and store daily base report in excel"
    specs = TaskResolver._extract_simple_specs(text, active_task=active_laptop)
    assert specs.get("brand") != "Microsoft", "Microsoft should not be extracted as hardware brand"
    assert specs.get("intended_use") == "office tasks"

    # Clause de-duplication test
    clause = AdaptiveQuestionSelector._clean_use_clause("office work laptop", "office tasks")
    assert clause == "", f"Expected suppressed use clause, got '{clause}'"

    q_text = AdaptiveQuestionSelector._compose_question(
        ctx={
            "product": "laptop",
            "intended_use": "office tasks",
            "known": {"intended_use": "office work", "model": "ThinkPad"}
        },
        grouped=[
            type("MockAttr", (), {
                "key": "screen_size",
                "label": "Screen Size",
                "tier": AttributeTier.HIGH_VALUE,
                "options": ["14 inch", "15.6 inch"],
                "pair_group": None,
                "verified_by_taxonomy": True,
            })()
        ]
    )
    assert "for office work for office tasks" not in q_text
    assert q_text.count("office") <= 1, f"Expected at most 1 office token, got '{q_text}'"


def test_scenario_18_llm_interview_cross_domain_fallback_scrub():
    """Scenario 18: Stale draft questions containing incompatible cross-task items (bicycle in laptop) are scrubbed."""
    scrubbed = asyncio.run(
        LLMInterviewGenerator.generate_interview_question(
            product="laptop",
            known_requirements={"budget": 600},
            fallback_question="What kind of riding will you be doing with your red bicycle?",
            active_task_context={"paused_products": ["red bicycle"]}
        )
    )
    assert "bicycle" not in scrubbed.lower()
    assert "riding" not in scrubbed.lower()


