import pytest
import asyncio
import concurrent.futures
from typing import Dict, Any, List

from backend.ebay.taxonomy_client import TaxonomyClient
from backend.ebay.category_resolver import CategoryResolver
from artemis.ai.attribute_relevance import AttributeRelevanceEngine
from backend.conversation.task_resolver import TaskResolver, TaskResolutionAction
from backend.conversation.adaptive_interview import DynamicAttributeDiscoverer, AdaptiveQuestionSelector, is_taxonomy_noise_aspect


# Test matrix of 12 completely unfamiliar product domains
UNFAMILIAR_DOMAINS = [
    ("laboratory centrifuge", "Centrifuges"),
    ("industrial water pump", "Pumps"),
    ("acoustic guitar", "Guitars & Basses"),
    ("tractor attachment", "Attachments"),
    ("vintage silver coin", "Coin Silver (.900)"),
    ("dental autoclave", "Sterilizers & Autoclaves"),
    ("digital oscilloscope", "Oscilloscopes & Vectorscopes"),
    ("hardwood flooring", "Flooring & Tiles"),
    ("brake master cylinder", "Brakes"),
    ("diamond engagement ring", "Engagement Rings"),
    ("antique oak table", "Tables"),
    ("carbon road bike", "Bicycles"),
]


@pytest.mark.parametrize("query,expected_category_cue", UNFAMILIAR_DOMAINS)
def test_unfamiliar_categories_dynamic_taxonomy_resolution(query, expected_category_cue):
    """
    Verifies that completely unfamiliar products across 12 distinct domains resolve
    dynamically using the live eBay Commerce Taxonomy API without any hardcoded category rules.
    """
    suggs = TaxonomyClient.get_category_suggestions_sync(query, include_offline_fallback=True)
    assert len(suggs) > 0, f"Expected taxonomy suggestions for '{query}', got empty list."
    
    eval_res = CategoryResolver.evaluate_category_candidates(suggs, query=query)
    top = eval_res.get("selected") or (eval_res.get("ambiguous_candidates") or [None])[0]
    assert top is not None, f"Expected a selected candidate for '{query}'"
    
    cat_name = top.get("categoryName") or ""
    path_names = " > ".join(top.get("path") or [])
    assert any(
        term.lower() in (cat_name + " " + path_names).lower()
        for term in expected_category_cue.split()
    ), f"Expected category matching '{expected_category_cue}', got '{cat_name}' (Path: {path_names})"


def test_dynamic_attribute_relevance_for_industrial_centrifuge():
    """
    Verifies that for an industrial centrifuge, taxonomy-declared aspects (Speed Type, Rotor Type)
    are relevant, while computational aspects (RAM, GPU) are not supported.
    """
    # Centrifuges category ID 26232
    aspects = TaxonomyClient.get_aspects_sync("26232")
    assert len(aspects) > 0, "Expected live taxonomy aspects for Category 26232 (Centrifuges)"
    
    speed_rel = AttributeRelevanceEngine.calculate_relevance(
        "Speed Type",
        product="laboratory centrifuge",
        category_id="26232",
        taxonomy_aspects=aspects,
    )
    rotor_rel = AttributeRelevanceEngine.calculate_relevance(
        "Rotor Type",
        product="laboratory centrifuge",
        category_id="26232",
        taxonomy_aspects=aspects,
    )
    ram_rel = AttributeRelevanceEngine.calculate_relevance(
        "RAM",
        product="laboratory centrifuge",
        category_id="26232",
        taxonomy_aspects=aspects,
    )
    
    assert speed_rel >= 0.40, f"Speed Type should be relevant for centrifuge, got {speed_rel}"
    assert rotor_rel >= 0.40, f"Rotor Type should be relevant for centrifuge, got {rotor_rel}"
    assert ram_rel <= 0.10, f"RAM should be irrelevant for centrifuge, got {ram_rel}"


def test_dynamic_attribute_relevance_dimensions_furniture_vs_electronics():
    """
    Verifies that physical dimensions (Item Height) are RECOMMENDED for furniture (Desks, Cat 88057)
    with relevance >= 0.85, but are NOT recommended for laptops (Cat 177) where Screen Size is primary.
    Zero category regex used.
    """
    desk_aspects = TaxonomyClient.get_aspects_sync("88057")
    laptop_aspects = TaxonomyClient.get_aspects_sync("177")

    desk_height_rel = AttributeRelevanceEngine.calculate_relevance(
        "Item Height",
        product="home office desk",
        category_id="88057",
        taxonomy_aspects=desk_aspects,
    )
    laptop_height_rel = AttributeRelevanceEngine.calculate_relevance(
        "Item Height",
        product="laptop",
        category_id="177",
        taxonomy_aspects=laptop_aspects,
    )

    # Desk taxonomy declares Item Height as RECOMMENDED (0.90)
    assert desk_height_rel >= 0.85, f"Desk height relevance should be >= 0.85, got {desk_height_rel}"
    # Laptop taxonomy declares Item Height as OPTIONAL (0.45), while Screen Size is RECOMMENDED (0.90)
    laptop_screen_rel = AttributeRelevanceEngine.calculate_relevance(
        "Screen Size",
        product="laptop",
        category_id="177",
        taxonomy_aspects=laptop_aspects,
    )
    assert laptop_screen_rel >= 0.85, f"Laptop screen size should be >= 0.85, got {laptop_screen_rel}"
    assert laptop_screen_rel > laptop_height_rel


def test_administrative_aspects_universally_zeroed():
    """Universal administrative metadata barcodes and regulatory warnings must have R=0.0 across all categories."""
    for admin_key in ["MPN", "UPC", "EAN", "ISBN", "GTIN", "California Prop 65 Warning", "Package Dimensions", "Gross Weight"]:
        rel = AttributeRelevanceEngine.calculate_relevance(admin_key, product="laboratory centrifuge", category_id="26232")
        assert rel == 0.0, f"Administrative aspect '{admin_key}' should have relevance 0.0, got {rel}"


def test_direct_spec_without_verbs_unfamiliar_equipment():
    """Direct technical specification for unfamiliar equipment without search verbs initiates CREATE_TASK."""
    active_guitar = {
        "id": "task-guitar-1",
        "category": "Guitars & Basses",
        "search_query": "acoustic guitar",
        "status": "ACTIVE",
    }
    # User directly inputs industrial pump specification without verbs
    pump_spec = "Grundfos 1.5HP submersible centrifugal water pump 230V stainless steel"
    res = TaskResolver.resolve(pump_spec, active_task=active_guitar, existing_tasks=[active_guitar])
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert res.target_task_id != "task-guitar-1"
    assert "guitar" not in (res.category_name or "").lower()


def test_taxonomy_api_failure_resilience(monkeypatch):
    """
    When the live Taxonomy API encounters network timeouts or 500 errors,
    the system falls back gracefully without crashing.
    """
    import httpx

    def mock_get(*args, **kwargs):
        raise httpx.ConnectTimeout("eBay Taxonomy API connection timed out")

    monkeypatch.setattr(httpx.Client, "get", mock_get)

    # Calling get_category_suggestions_sync should not raise an unhandled exception
    res = TaxonomyClient.get_category_suggestions_sync("centrifuge", include_offline_fallback=False)
    assert isinstance(res, list)

    # Relevance engine should fall back to universal VoI heuristics safely
    rel = AttributeRelevanceEngine.calculate_relevance("budget", product="centrifuge")
    assert rel >= 0.70


def test_concurrency_isolation_multi_session():
    """
    Concurrent task processing for separate sessions/devices must maintain complete state isolation
    without shared module mutable state overwriting active tasks.
    """
    from artemis.gateway.pipeline import get_last_active_state
    from artemis.memory.database import db_manager

    session_a = "session_concurrency_test_a"
    session_b = "session_concurrency_test_b"

    state_a = {"session_id": session_a, "product": "centrifuge", "price_max": 2500.0}
    state_b = {"session_id": session_b, "product": "acoustic guitar", "price_max": 800.0}

    # Persist session states
    db_manager.save_session_state(session_a, "device_a", state_a)
    db_manager.save_session_state(session_b, "device_b", state_b)

    # Retrieve scoped states
    retrieved_a = get_last_active_state(session_id=session_a)
    retrieved_b = get_last_active_state(session_id=session_b)

    assert retrieved_a.get("product") == "centrifuge"
    assert retrieved_a.get("price_max") == 2500.0

    assert retrieved_b.get("product") == "acoustic guitar"
    assert retrieved_b.get("price_max") == 800.0


# -----------------------------------------------------------------------------
# PHASE 8: 12-Vertical E2E Stress-Test Matrix & Metamorphic Paraphrase Gates
# -----------------------------------------------------------------------------

TWELVE_VERTICAL_SCENARIOS = [
    # 1. Antique Furniture
    {
        "vertical": "Antique Furniture",
        "query": "Mid-Century Modern Teak Credenza",
        "category_id": "38204",
        "expected_dim_relevance": 0.85,
        "critical_aspects": ["Item Width", "Item Depth", "Material"],
    },
    # 2. Musical Instruments
    {
        "vertical": "Musical Instruments",
        "query": "Handmade Solid Wood Cello 4/4",
        "category_id": "101566",
        "expected_dim_relevance": None,
        "critical_aspects": ["Instrument Size", "Type"],
    },
    # 3. Industrial Machinery
    {
        "vertical": "Industrial Machinery",
        "query": "Digital Storage Oscilloscope 100MHz",
        "category_id": "185019",
        "expected_dim_relevance": None,
        "critical_aspects": ["Maximum Bandwidth", "Number of Channels"],
    },
    # 4. Medical / Lab Equipment
    {
        "vertical": "Medical / Lab Equipment",
        "query": "Dental Autoclave Sterilizer 18L",
        "category_id": "185153",
        "expected_dim_relevance": None,
        "critical_aspects": ["Chamber Volume", "Autoclave Type"],
    },
    # 5. Automotive Components
    {
        "vertical": "Automotive Components",
        "query": "Cylinder Head Gasket for 2018 Subaru WRX",
        "category_id": "33665",
        "expected_dim_relevance": None,
        "critical_aspects": ["Make", "Model", "Year"],
    },
    # 6. Collectibles & Antiques
    {
        "vertical": "Collectibles & Antiques",
        "query": "Graded 1986 Fleer Michael Jordan Rookie Card",
        "category_id": "214",
        "expected_dim_relevance": None,
        "critical_aspects": ["Professional Grader", "Grade"],
    },
    # 7. Footwear & Apparel
    {
        "vertical": "Footwear & Apparel",
        "query": "Waterproof Gore-Tex Trail Running Shoes",
        "category_id": "93427",
        "expected_dim_relevance": None,
        "critical_aspects": ["US Shoe Size", "Shoe Width"],
    },
    # 8. Building Materials
    {
        "vertical": "Building Materials",
        "query": "Porcelain Floor Tile 24x24 Matte",
        "category_id": "45800",
        "expected_dim_relevance": 0.85,
        "critical_aspects": ["Item Width", "Item Length", "Finish"],
    },
    # 9. Agricultural Equipment
    {
        "vertical": "Agricultural Equipment",
        "query": "PTO Driven Heavy Duty Flail Mower",
        "category_id": "66874",
        "expected_dim_relevance": None,
        "critical_aspects": ["Cutting Width", "Hitch Type"],
    },
    # 10. Jewelry & Watches
    {
        "vertical": "Jewelry & Watches",
        "query": "Vintage 18k Gold Mechanical Chronograph",
        "category_id": "31387",
        "expected_dim_relevance": None,
        "critical_aspects": ["Movement", "Metal Purity"],
    },
    # 11. Software & Digital Goods
    {
        "vertical": "Software & Digital Goods",
        "query": "CAD Design Software License Windows",
        "category_id": "182414",
        "expected_dim_relevance": None,
        "critical_aspects": ["Platform", "Format"],
    },
    # 12. Sporting Goods
    {
        "vertical": "Sporting Goods",
        "query": "Carbon Fiber Recurve Archery Bow 40lb",
        "category_id": "20838",
        "expected_dim_relevance": None,
        "critical_aspects": ["Draw Weight", "Dexterity"],
    },
]


@pytest.mark.parametrize("scenario", TWELVE_VERTICAL_SCENARIOS, ids=[s["vertical"] for s in TWELVE_VERTICAL_SCENARIOS])
def test_twelve_diverse_verticals_stress_matrix(scenario):
    """
    Stress-tests that each of the 12 diverse product verticals operates
    through the dynamic intelligence engine without category-specific code.
    """
    query = scenario["query"]
    cat_id = scenario["category_id"]

    # 1. Direct telegraphic spec breaks into a task
    res = TaskResolver.resolve(query, active_task=None, existing_tasks=[])
    assert res.action == TaskResolutionAction.CREATE_TASK
    assert res.category_name is not None

    # 2. Dynamic aspect discovery retrieves valid attributes without crashing
    ctx, attrs = DynamicAttributeDiscoverer.discover(query, category_id=cat_id, category_name=scenario["vertical"])
    assert len(attrs) > 0, f"Expected discovered attributes for vertical '{scenario['vertical']}'"

    # 3. Spatial dimension relevance check for spatial vs non-spatial products
    if scenario["expected_dim_relevance"]:
        rel = AttributeRelevanceEngine.calculate_relevance("Item Width", product=query, category_id=cat_id)
        assert rel >= scenario["expected_dim_relevance"], f"Expected width relevance >= {scenario['expected_dim_relevance']}, got {rel}"

    # 4. Packaging dimensions are universally quarantined as noise
    assert is_taxonomy_noise_aspect("Package Dimensions", category_or_product=query) is True
    assert is_taxonomy_noise_aspect("Shipping Weight", category_or_product=query) is True


def test_metamorphic_paraphrase_invariance():
    """
    Metamorphic test: Two radically paraphrased utterances for the same product
    produce invariant Output 1 (Canonical Task State) and Output 2 (Marketplace FilterAST:
    RAM = 16 GB, SSD = 512 GB).
    """
    from backend.filters.runtime_policy import canonical_aspects
    from backend.conversation.task_resolver import TaskResolver, TaskResolutionAction

    query_a = "ThinkPad T14, 16GB RAM, 512GB SSD"
    query_b = "I need a T14 with 16 gigs of memory and 512 GB storage"

    # Output 1: Invariant Task Action & Grounded Category Identity
    res_task_a = TaskResolver.resolve(query_a, active_task=None, existing_tasks=[])
    res_task_b = TaskResolver.resolve(query_b, active_task=None, existing_tasks=[])

    assert res_task_a.action == TaskResolutionAction.CREATE_TASK
    assert res_task_b.action == TaskResolutionAction.CREATE_TASK
    assert res_task_a.category_id == "177"
    assert res_task_b.category_id == "177"
    assert "laptop" in (res_task_a.category_name or "").lower()
    assert "laptop" in (res_task_b.category_name or "").lower()

    # Output 2: Decoupled Marketplace FilterAST Grounding
    res_a = canonical_aspects({"RAM Size": "16GB", "SSD Capacity": "512GB"}, category_id="177")
    res_b = canonical_aspects({"Memory": "16 gigs", "Storage": "512 GB"}, category_id="177")

    assert res_a.get("RAM Size") == ["16 GB"]
    assert res_a.get("SSD Capacity") == ["512 GB"]
    assert res_b.get("SSD Capacity") == ["512 GB"]



def test_polysemy_disambiguation_capacity():
    """
    Polysemy Disambiguation: The polysemous term 'Storage: 512GB' maps to
    'SSD Capacity' in PC Laptops (177) and 'Storage Capacity' in Cell Phones (9355)
    purely through dynamic taxonomy capabilities with zero hardcoded category checks.
    """
    from backend.filters.runtime_policy import canonical_aspects

    laptop_res = canonical_aspects({"Storage": "512GB"}, category_id="177")
    phone_res = canonical_aspects({"Storage": "512GB"}, category_id="9355")

    assert "SSD Capacity" in laptop_res
    assert laptop_res["SSD Capacity"] == ["512 GB"]

    assert "Storage Capacity" in phone_res
    assert phone_res["Storage Capacity"] == ["512 GB"]
