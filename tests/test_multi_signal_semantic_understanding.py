"""Tests for Authority 2: Universal Multi-Signal Semantic Understanding Engine.

Verifies:
1. Algorithmic morphological lemmatization across English nouns (zero hardcoded dictionaries).
2. Functional intent mapping with calibrated confidence tiers:
   - Medium confidence (0.50 <= Score < 0.82) -> CLARIFY with 2-3 candidates.
   - High confidence (>= 0.82) -> CREATE_TASK.
   - Low confidence (< 0.50) -> CLARIFY with open prompt.
3. Telegraphic queries with zero search verbs.
4. Coreference & task restoration (unambiguous vs ambiguous).
5. Dynamic prepositional classification (intended use vs placement vs compatibility).
"""

import pytest
from backend.conversation.task_resolver import TaskResolver, TaskResolutionAction
from backend.conversation.semantic_arbiter import (
    algorithmic_noun_lemmatize,
    stem_morphological_token,
    extract_functional_intent,
    classify_prepositional_for_target,
    MultiSignalSemanticArbiter,
    ConfidenceTier,
)


def test_algorithmic_noun_lemmatization_replaces_hardcoded_tables():
    """Verify general algorithmic English morphology handles irregulars, plurals, and invariants."""
    cases = {
        # Umlaut & mutation plurals
        "mice": "mouse",
        "men": "man",
        "women": "woman",
        "children": "child",
        "feet": "foot",
        "teeth": "tooth",
        "geese": "goose",
        "oxen": "ox",
        # Fricative voicing mutations (-ves -> -fe or -f)
        "knives": "knife",
        "wives": "wife",
        "lives": "life",
        "leaves": "leaf",
        "shelves": "shelf",
        "calves": "calf",
        "wolves": "wolf",
        "thieves": "thief",
        # Consonant + -ies -> -y
        "accessories": "accessory",
        "categories": "category",
        "batteries": "battery",
        "cherries": "cherry",
        # Invariants (plurale tantum)
        "glasses": "glasses",
        "sunglasses": "sunglasses",
        "jeans": "jeans",
        "pants": "pants",
        "clothes": "clothes",
        "series": "series",
        "species": "species",
        "scissors": "scissors",
        # Tech acronyms
        "gpus": "gpu",
        "cpus": "cpu",
        "ssds": "ssd",
        # Standard regular plurals
        "shoes": "shoe",
        "headphones": "headphone",
        "earbuds": "earbud",
        "bicycles": "bicycle",
        "watches": "watch",
        "boxes": "box",
        # Unfamiliar vertical terms
        "centrifuges": "centrifuge",
        "oscilloscopes": "oscilloscope",
        "autoclaves": "autoclave",
        "mowers": "mower",
        "chronographs": "chronograph",
        "gaskets": "gasket",
        "tiles": "tile",
        "bows": "bow",
        # Latin -us preservation
        "status": "status",
        "virus": "virus",
        "focus": "focus",
    }
    for plural, expected_singular in cases.items():
        stemmed = algorithmic_noun_lemmatize(plural)
        assert stemmed == expected_singular, f"Expected '{plural}' to lemmatize to '{expected_singular}', got '{stemmed}'"


def test_verb_participle_and_deverbal_morphology():
    """Verify verbal gerund (-ing) and deverbal (-ment) morphology for taxonomy alignment."""
    assert stem_morphological_token("measuring") == "measure"
    assert stem_morphological_token("measurement") == "measure"
    assert stem_morphological_token("running") == "run"
    assert stem_morphological_token("cycling") == "cycle"
    assert stem_morphological_token("operating") == "operate"
    assert stem_morphological_token("sterilizing") == "sterilize"


def test_functional_intent_medium_confidence_clarify():
    """Medium confidence query ('something to measure temperature') must trigger CLARIFY with candidate chips."""
    query = "I need something to measure temperature"
    res = TaskResolver.resolve(query, active_task=None, existing_tasks=[])

    assert res.action == TaskResolutionAction.CLARIFY, f"Expected CLARIFY, got {res.action}"
    assert len(res.ambiguous_candidates) >= 2, "Expected multiple candidate categories presented"
    candidate_names = [str(c.get("categoryName") or "") for c in res.ambiguous_candidates]
    assert any("thermometer" in name.lower() for name in candidate_names), "Expected thermometer categories"
    assert res.clarification_question is not None
    assert "thermometer" in res.clarification_question.lower()


def test_direct_product_high_confidence_create_task():
    """Concrete unambiguous product query ('Cooking thermometer under $30') directly creates task."""
    query = "Cooking thermometer under $30"
    res = TaskResolver.resolve(query, active_task=None, existing_tasks=[])

    assert res.action == TaskResolutionAction.CREATE_TASK, f"Expected CREATE_TASK, got {res.action}"
    assert res.category_id == "43421" or "cooking" in (res.category_name or "").lower()
    assert res.extracted_budget == 30.0 or res.budget_max == 30.0


def test_telegraphic_query_zero_verbs_high_confidence():
    """Telegraphic product declaration ('Mid-Century Modern Teak Credenza') resolves without search verbs."""
    query = "Mid-Century Modern Teak Credenza"
    res = TaskResolver.resolve(query, active_task=None, existing_tasks=[])

    assert res.action == TaskResolutionAction.CREATE_TASK
    assert res.category_id is not None
    assert "credenza" in str(res.product_head or "").lower() or "credenza" in str(res.search_query or "").lower()


def test_coreference_restoration_unambiguous():
    """Unambiguous task restoration ('Let's return to the bike') targets the exact prior task ID."""
    bicycle_task = {
        "id": "task-bike-101",
        "category": "Bicycles",
        "resolved_category_name": "Bicycles",
        "search_query": "road bicycle",
        "status": "PAUSED",
    }
    active_laptop = {
        "id": "task-laptop-202",
        "category": "PC Laptops & Netbooks",
        "resolved_category_name": "PC Laptops & Netbooks",
        "search_query": "ThinkPad T14",
        "status": "ACTIVE",
    }
    query = "Let's go back to the bike"
    res = TaskResolver.resolve(query, active_task=active_laptop, existing_tasks=[active_laptop, bicycle_task])

    assert res.action == TaskResolutionAction.RESTORE_TASK
    assert res.target_task_id == "task-bike-101"


def test_coreference_restoration_ambiguous_triggers_clarify():
    """Ambiguous task restoration ('Switch back to the laptop') with 2 laptop tasks triggers CLARIFY."""
    laptop_task_1 = {
        "id": "task-laptop-1",
        "category": "PC Laptops & Netbooks",
        "resolved_category_name": "PC Laptops & Netbooks",
        "search_query": "ThinkPad T14",
        "status": "PAUSED",
    }
    laptop_task_2 = {
        "id": "task-laptop-2",
        "category": "PC Laptops & Netbooks",
        "resolved_category_name": "PC Laptops & Netbooks",
        "search_query": "Dell XPS 15",
        "status": "PAUSED",
    }
    active_bike = {
        "id": "task-bike-3",
        "category": "Bicycles",
        "resolved_category_name": "Bicycles",
        "search_query": "trek bicycle",
        "status": "ACTIVE",
    }
    query = "Switch back to the laptop search"
    res = TaskResolver.resolve(query, active_task=active_bike, existing_tasks=[active_bike, laptop_task_1, laptop_task_2])

    assert res.action == TaskResolutionAction.CLARIFY
    assert len(res.ambiguous_candidates) == 2
    cand_ids = {c.get("task_id") for c in res.ambiguous_candidates}
    assert cand_ids == {"task-laptop-1", "task-laptop-2"}


def test_low_confidence_unspecified_product():
    """Vague query without product objective ('I want something nice') triggers low-confidence CLARIFY."""
    query = "I want something nice"
    res = TaskResolver.resolve(query, active_task=None, existing_tasks=[])

    assert res.action == TaskResolutionAction.CLARIFY
    assert res.clarification_question is not None


def test_dynamic_prepositional_target_classification():
    """Verify 'for <phrase>' clauses classify into INTENDED_USE, PLACEMENT, or COMPATIBILITY without static lists."""
    use_type, use_val = classify_prepositional_for_target("coding and virtual machines")
    assert use_type == "INTENDED_USE"

    place_type, place_val = classify_prepositional_for_target("living room")
    assert place_type == "PLACEMENT"
    assert place_val == "Living Room"

    compat_type, compat_val = classify_prepositional_for_target("2018 Subaru WRX")
    assert compat_type == "COMPATIBILITY"
    assert "Subaru" in compat_val

    compat_phone, _ = classify_prepositional_for_target("iPhone 15 Pro")
    assert compat_phone == "COMPATIBILITY"
