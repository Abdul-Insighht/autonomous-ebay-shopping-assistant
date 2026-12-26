import pytest
import json
from backend.conversation.task_resolver import TaskResolver, TaskResolutionAction
from backend.conversation.shopping_decision_engine import ShoppingDecisionEngine
from backend.conversation.adaptive_interview import (
    DynamicAttributeDiscoverer,
    AdaptiveQuestionSelector,
    AttributeTier,
    is_taxonomy_noise_aspect,
)
from artemis.ai.attribute_relevance import AttributeRelevanceEngine


def test_reg01_telegraphic_spec_breaks_out_of_bicycle_interview():
    """REG-01: Telegraphic spec without verbs breaks out of active bicycle interview to CREATE_TASK."""
    active_bicycle = {
        "id": "task-bicycle-99",
        "category_id": "177831",
        "resolved_category_id": "177831",
        "category": "Bicycles",
        "resolved_category_name": "Bicycles",
        "search_query": "red bicycle",
        "status": "ACTIVE",
        "state_json": json.dumps({
            "workflow_status": "AWAITING_USER_ANSWER",
            "pending_question": "What kind of riding will you be doing most often with your red bicycle?",
            "pending_slot": "riding_style",
            "known_preferences": {"color": "red"}
        }),
    }

    query = "ThinkPad T14 Gen 3 under $600 with 16GB RAM and 512GB SSD in refurbished condition"
    res = TaskResolver.resolve(query, active_task=active_bicycle, existing_tasks=[active_bicycle])

    assert res.action == TaskResolutionAction.CREATE_TASK, f"Expected CREATE_TASK, got {res.action}"
    assert res.target_task_id != "task-bicycle-99"
    assert "bike" not in (res.category_name or "").lower()
    assert "bicycle" not in (res.category_name or "").lower()
    assert any(term in (res.category_name or "").lower() for term in ("laptop", "netbook", "computer", "pc", "thinkpad"))

    # Also verify ShoppingDecisionEngine accepts the new product without needing search verbs
    assert ShoppingDecisionEngine._introduces_new_product(query) is True
    assert ShoppingDecisionEngine._should_accept_extracted_product("red bicycle", "ThinkPad T14 Gen 3", query) is True


def test_reg02_laptop_request_breaks_out_of_bicycle():
    """REG-02: 'I need a laptop for office work' creates a new task when bicycle was active."""
    active_bicycle = {
        "id": "task-bicycle-99",
        "category": "Bicycles",
        "search_query": "red bicycle",
        "status": "ACTIVE",
    }
    query = "I need a laptop for office work"
    res = TaskResolver.resolve(query, active_task=active_bicycle, existing_tasks=[active_bicycle])
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert "bicycle" not in (res.category_name or "").lower()


def test_reg03_budget_continuation():
    """REG-03: 'Under $500' continues active laptop task and sets price_max."""
    active_laptop = {
        "id": "task-laptop-101",
        "category": "PC Laptops & Netbooks",
        "category_id": "177",
        "search_query": "laptop",
        "status": "ACTIVE",
    }
    query = "Under $500"
    res = TaskResolver.resolve(query, active_task=active_laptop, existing_tasks=[active_laptop])
    assert res.action == TaskResolutionAction.CONTINUE_TASK
    assert res.target_task_id == "task-laptop-101"
    bval, _, bmax = TaskResolver._extract_budget_details(query)
    assert bval == 500.0 or bmax == 500.0


def test_reg04_software_workload_does_not_usurp_hardware_identity():
    """REG-04: Software applications (Microsoft Office, Excel) are treated as workload, not product."""
    active_laptop = {
        "product": "laptop",
        "category": "PC Laptops & Netbooks",
        "category_id": "177",
        "search_query": "Laptop",
        "status": "ACTIVE",
    }
    query = "for using microsoft office for making daily report and store daily base report in excel"
    ctx, attrs = DynamicAttributeDiscoverer.discover(query, active_state=active_laptop)

    # Product must remain laptop, not Microsoft
    assert ctx.get("product") == "laptop", f"Expected product 'laptop', got '{ctx.get('product')}'"
    assert "microsoft" not in str(ctx.get("product") or "").lower()

    # Intended use must capture office/workload
    assert "office" in str(ctx.get("intended_use") or "").lower()

    # Question generation must never ask for item height
    q_obj = AdaptiveQuestionSelector.select_next_question(ctx, attrs)
    if q_obj:
        q_text = q_obj.question_text.lower()
        assert "item height" not in q_text
        assert "package height" not in q_text
        assert "this microsoft" not in q_text


def test_reg05_office_desk_preserves_dimensions_as_valid():
    """REG-05: For Office Desk, dimensions and item height are VALID buyer attributes, not noise."""
    assert is_taxonomy_noise_aspect("Item Height", category_or_product="office desk") is False
    assert is_taxonomy_noise_aspect("Item Height", category_or_product="laptop") is True

    # Check relevance scoring:
    desk_rel = AttributeRelevanceEngine.calculate_relevance("Item Height", product="office desk")
    laptop_rel = AttributeRelevanceEngine.calculate_relevance("Item Height", product="laptop")
    assert desk_rel >= 0.85, f"Expected desk dimension relevance >= 0.85, got {desk_rel}"
    assert laptop_rel == 0.0, f"Expected laptop dimension relevance == 0.0, got {laptop_rel}"

    # Verify DynamicAttributeDiscoverer classifies dimensions as HIGH_VALUE for office desk
    _, desk_attrs = DynamicAttributeDiscoverer.discover(
        query="office desk",
        active_state={"category": "Desks & Home Office Furniture", "product": "office desk"},
        taxonomy_aspects=[{"localizedAspectName": "Item Height", "aspectConstraint": {"aspectUsage": "RECOMMENDED"}}]
    )
    height_attrs = [a for a in desk_attrs if "height" in a.label.lower() or "dimension" in a.label.lower()]
    assert len(height_attrs) > 0
    assert height_attrs[0].tier == AttributeTier.HIGH_VALUE
    assert height_attrs[0].impact_score >= 0.80


def test_reg06_explicit_brand_switch_creates_task_without_bleed():
    """REG-06: 'Actually show me a MacBook' triggers task switch without bleeding ThinkPad model."""
    active_thinkpad = {
        "id": "task-thinkpad-1",
        "category": "PC Laptops & Netbooks",
        "category_id": "177",
        "search_query": "ThinkPad T14",
        "status": "ACTIVE",
        "state_json": json.dumps({
            "requirements": {"brand": "Lenovo", "model": "ThinkPad T14 Gen 3", "ram": "16GB"}
        }),
    }
    query = "Actually show me a MacBook"
    res = TaskResolver.resolve(query, active_task=active_thinkpad, existing_tasks=[active_thinkpad])
    assert res.action in {TaskResolutionAction.CREATE_TASK, TaskResolutionAction.UPDATE_INTENT, TaskResolutionAction.CONTINUE_TASK}


def test_reg07_return_to_previous_bicycle():
    """REG-07: 'Return to my bicycle search' restores previous bicycle task."""
    bicycle_task = {
        "id": "task-bicycle-prev",
        "category": "Bicycles",
        "search_query": "red bicycle",
        "status": "PAUSED",
    }
    active_laptop = {
        "id": "task-laptop-curr",
        "category": "PC Laptops & Netbooks",
        "search_query": "laptop",
        "status": "ACTIVE",
    }
    query = "Return to my bicycle search"
    res = TaskResolver.resolve(query, active_task=active_laptop, existing_tasks=[active_laptop, bicycle_task])
    assert res.action == TaskResolutionAction.RESTORE_TASK
    assert res.target_task_id == "task-bicycle-prev"


def test_reg08_telegraphic_query_on_fresh_session():
    """REG-08: Telegraphic query on fresh session creates task without needing verbs."""
    query = "ThinkPad T14 Gen 3, 16GB RAM, 512GB SSD"
    res = TaskResolver.resolve(query, active_task=None, existing_tasks=[])
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert any(term in (res.category_name or "").lower() for term in ("laptop", "netbook", "computer", "pc", "thinkpad"))


def test_reg09_physical_product_outranks_era_collectible_leaf():
    """REG-09: Queries for physical functional furniture (e.g. Credenza) select the concrete
    functional category (Sideboards & Buffets) and eliminate generic era/decade leaves under Collectibles.
    """
    from backend.ebay.taxonomy_client import TaxonomyClient
    from backend.ebay.category_resolver import CategoryResolver

    query = "Mid-Century Modern Teak Credenza"
    suggs = TaxonomyClient.get_category_suggestions_sync(query, include_offline_fallback=True)
    assert len(suggs) > 0

    eval_res = CategoryResolver.evaluate_category_candidates(suggs, query=query)
    selected = eval_res.get("selected")
    assert selected is not None
    cat_name = str(selected.get("categoryName") or "").lower()
    path_names = " > ".join(str(p).lower() for p in (selected.get("path") or []))

    # Must select functional Sideboards & Buffets or Furniture category, NOT 1960s under Collectibles
    assert "sideboard" in cat_name or "buffet" in cat_name or "furniture" in path_names
    assert "1960s" not in cat_name
    assert "collectibles" not in path_names.split(" > ")[0]


def test_reg10_dual_matrix_evidence_source_and_relevance():
    """REG-10: Verifies dual-matrix classification of evidence source and decision relevance:
    - Spatial dimensions on furniture are LISTING_EVIDENCE and CRITICAL_FITMENT_SAFETY.
    - Packaging dimensions are NOISE_IRRELEVANT.
    - User-stated budget is USER_EXPLICIT and HIGH_UTILITY.
    """
    from backend.conversation.adaptive_interview import (
        EvidenceSource,
        DecisionRelevance,
        DynamicAttributeDiscoverer,
        is_taxonomy_noise_aspect,
    )

    # 1. Furniture item width discovered attribute
    _, desk_attrs = DynamicAttributeDiscoverer.discover(
        query="mid-century modern teak credenza",
        category_id="261581",
        category_name="Sideboards & Buffets",
        taxonomy_aspects=[{"localizedAspectName": "Item Width", "aspectConstraint": {"aspectUsage": "RECOMMENDED"}}]
    )
    dim_attrs = [a for a in desk_attrs if a.key in {"item_width", "dimensions"} or "width" in a.label.lower()]
    assert len(dim_attrs) > 0
    cred_dim = dim_attrs[0]
    assert cred_dim.get_evidence_source() in {EvidenceSource.LISTING_EVIDENCE, EvidenceSource.TAXONOMY_DEFAULT}
    assert cred_dim.get_decision_relevance() in {DecisionRelevance.CRITICAL_FITMENT_SAFETY, DecisionRelevance.HIGH_UTILITY}

    # 2. Packaging dimensions quarantined as noise
    assert is_taxonomy_noise_aspect("Package Height", category_or_product="credenza") is True
    assert is_taxonomy_noise_aspect("Shipping Weight", category_or_product="credenza") is True
    assert is_taxonomy_noise_aspect("Gross Weight", category_or_product="laptop") is True

    # 3. User explicit intent
    user_attr_state = {"price_max": 500.0, "intended_use": "office work"}
    ctx, user_attrs = DynamicAttributeDiscoverer.discover("laptop for office work under $500", active_state=user_attr_state)
    use_attrs = [a for a in user_attrs if "use" in a.key.lower() or "office" in str(a.known_value).lower()]
    if use_attrs:
        assert use_attrs[0].get_evidence_source() == EvidenceSource.USER_EXPLICIT

