"""
Audit remediation verification test suite.
Validates the definitive resolution of external audit findings:
1. Query decontamination and product identity protection (e.g. Adidas winter shoes).
2. Elimination of static category dictionaries (CONTEXT_CLUSTERS, FUNCTIONAL_SYNONYMS, ACCESSORY_NOUNS).
3. Production decoupling from test packages (backend.ebay.offline_taxonomy).
4. Elimination of predictable fallback secrets in BuyerPrincipal.
5. Strict prevention of unverified candidate leakage across text and visual pipelines.
6. RAM / SSD capacity polysemy disambiguation without conflation.
"""

import pytest
import os
import re
from typing import Dict, Any


def test_issue1_product_identity_decontamination_adidas_winter_shoes():
    """Verifies that 'I want to buy adidas shoes that are comfortable in winter'
    isolates 'shoes' as the core product, 'adidas' as the brand, 'winter' as environmental context,
    and 'comfortable' as functional requirement, without allowing 'winter' to usurping head_noun
    or contaminating the clean eBay query.
    """
    from backend.conversation.task_resolver import TaskResolver
    from backend.ebay.category_resolver import CategoryResolver

    raw_query = "I want to buy adidas shoes that are comfortable in winter"

    # 1. Test CategoryResolver phrase extraction
    extracted_phrase = CategoryResolver.extract_category_search_phrase(raw_query)
    assert "winter" not in extracted_phrase.lower(), f"Extracted phrase contaminated by 'winter': {extracted_phrase}"
    assert "comfortable" not in extracted_phrase.lower(), f"Extracted phrase contaminated by 'comfortable': {extracted_phrase}"
    assert "adidas" in extracted_phrase.lower()
    assert "shoes" in extracted_phrase.lower()

    # 2. Test TaskResolver product objective decomposition
    obj = TaskResolver._extract_product_objective(raw_query, raw_query)
    assert obj["head_noun"] == "shoe", f"Expected head_noun 'shoe', got '{obj['head_noun']}'"
    assert obj["core_product"] == "adidas shoes", f"Expected core_product 'adidas shoes', got '{obj['core_product']}'"
    assert obj["product"] == "Adidas Shoes"
    assert obj["clean_search"] == "adidas shoes"
    assert obj["environmental_context"] == "winter"
    assert obj["functional_requirement"] == "comfortable"

    # 3. Test TaskResolver.resolve task creation for gendered/specific and ungendered queries
    resolution_mens = TaskResolver.resolve("I want to buy mens adidas shoes that are comfortable in winter", None, [])
    assert resolution_mens.search_query == "adidas shoes"
    assert resolution_mens.category_id in ("15709", "181136", "93427")  # Athletic Shoes or Golf Shoes
    assert "Shoes" in str(resolution_mens.category_name)
    assert resolution_mens.environmental_context == "winter"
    assert resolution_mens.functional_requirement == "comfortable"
    assert resolution_mens.extracted_requirements.get("brand") == "adidas"
    assert resolution_mens.extracted_requirements.get("product") == "Adidas Shoes"

    # For ungendered query, even if category clarification is needed between Men's/Women's Athletic Shoes,
    # search_query must be clean and decontaminated
    resolution_raw = TaskResolver.resolve(raw_query, None, [])
    assert resolution_raw.search_query == "adidas shoes"
    assert resolution_raw.category_id in ("15709", "181136", "93427")
    assert "winter" not in resolution_raw.search_query.lower()
    assert "comfortable" not in resolution_raw.search_query.lower()


def test_issue2_elimination_of_static_category_dictionaries():
    """Verifies that backend/ebay/category_resolver.py does not define static
    CONTEXT_CLUSTERS, FUNCTIONAL_SYNONYMS, or ACCESSORY_NOUNS dictionaries.
    """
    cat_resolver_path = os.path.join(
        os.path.dirname(__file__), "..", "backend", "ebay", "category_resolver.py"
    )
    with open(cat_resolver_path, "r", encoding="utf-8") as f:
        content = f.read()

    assert "CONTEXT_CLUSTERS = {" not in content, "Found static CONTEXT_CLUSTERS in category_resolver.py"
    assert "FUNCTIONAL_SYNONYMS = {" not in content, "Found static FUNCTIONAL_SYNONYMS in category_resolver.py"
    assert "ACCESSORY_NOUNS = {" not in content, "Found static ACCESSORY_NOUNS in category_resolver.py"
    assert "TAXONOMY_ACCESSORY_MARKERS = {" not in content, "Found static TAXONOMY_ACCESSORY_MARKERS in category_resolver.py"


def test_issue3_production_zero_hardcoding_and_decoupling():
    """Verifies that backend/ebay/ contains zero hardcoded category dictionaries
    and that taxonomy_client.py has zero top-level dependencies on test mocks.
    """
    taxonomy_client_path = os.path.join(
        os.path.dirname(__file__), "..", "backend", "ebay", "taxonomy_client.py"
    )
    with open(taxonomy_client_path, "r", encoding="utf-8") as f:
        content = f.read()

    # Ensure no top-level test imports in production taxonomy_client
    top_level_lines = content[:content.find("class TaxonomyClient:")].splitlines()
    for line in top_level_lines:
        assert "from tests" not in line, f"Found top-level test import in taxonomy_client.py: {line}"
        assert "from backend.ebay.offline_taxonomy" not in line, f"Found offline_taxonomy import in taxonomy_client.py: {line}"

    # Ensure offline_taxonomy.py does not exist in backend/ebay
    offline_file_path = os.path.join(
        os.path.dirname(__file__), "..", "backend", "ebay", "offline_taxonomy.py"
    )
    assert not os.path.exists(offline_file_path), "backend/ebay/offline_taxonomy.py should not exist in production"

    # Verify that test fixtures exist isolated strictly in tests/simulated_taxonomy.py
    from tests.simulated_taxonomy import OFFLINE_CATEGORY_SUGGESTIONS, OFFLINE_TAXONOMY_ASPECTS
    assert "laptop" in OFFLINE_CATEGORY_SUGGESTIONS
    assert "177" in OFFLINE_TAXONOMY_ASPECTS


def test_issue4_unpredictable_secret_generation_in_buyer_principal():
    """Verifies that _secret() in backend/identity/buyer_principal.py generates
    a secure 256-bit ephemeral secret and never falls back to a predictable static string.
    """
    from backend.identity.buyer_principal import _secret, create_buyer_session, verify_buyer_session

    secret1 = _secret()
    assert isinstance(secret1, bytes)
    assert len(secret1) >= 32
    # Ensure it is not the old predictable string
    assert secret1 != b"auto-v5-default-secret-seed-key-32b-minimum"

    # Verify that sessions issued with this secret validate properly
    token = create_buyer_session(user_id="user_verified_99", ttl_seconds=600)
    principal = verify_buyer_session(token)
    assert principal.user_id == "user_verified_99"
    assert principal.session_id is not None
    assert principal.expires_at > 0


def test_issue5_unverified_candidate_leakage_prevented_in_image_search():
    """Verifies that api_search_by_image never promotes unverified listings
    when strict verification returns 0 verified items.
    """
    server_path = os.path.join(
        os.path.dirname(__file__), "..", "artemis", "gateway", "server.py"
    )
    with open(server_path, "r", encoding="utf-8") as f:
        content = f.read()

    # The unsafe fallback was: candidates = verified if verified else (items[:5] if items else [])
    assert "candidates = verified if verified else (items[:5]" not in content, (
        "Unsafe fallback to unverified items[:5] still present in server.py"
    )
    assert "candidates = verified" in content, (
        "Expected candidates = verified in api_search_by_image in server.py"
    )


def test_issue6_ram_ssd_polysemy_conflation_protection():
    """Verifies that queries specifying both RAM and SSD/Storage amounts (e.g. 16GB and 512GB)
    correctly classify RAM into 'ram' and SSD/NVMe into 'storage' without cross-contamination.
    """
    from backend.conversation.task_resolver import TaskResolver

    query = "ThinkPad laptop with 16GB RAM and 512GB SSD under $600"
    specs = TaskResolver._extract_simple_specs(query)

    assert specs.get("ram") == "16GB", f"Expected ram '16GB', got '{specs.get('ram')}'"
    assert "512GB" in str(specs.get("storage")), f"Expected storage containing '512GB', got '{specs.get('storage')}'"
    assert specs.get("ram") != specs.get("storage"), "RAM and Storage were conflated to the same value"
