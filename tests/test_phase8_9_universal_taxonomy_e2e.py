"""Phase 8.9 — Universal 16-Category Dynamic Taxonomy End-to-End & Production Safety Tests.

Proves:
1. Runtime initialization (CompatibilityResolver / RegistryStore.seed_default_matrix)
   seeds ZERO hardcoded categories, brand lists, or category aspect matrices.
2. Dynamic taxonomy discovery marks only taxonomy_api as verified metadata;
   unverified browse_api / UI channels stay honestly 'unverified'.
3. AttributeRelevanceEngine derives MPN/dimension/spec relevance purely from
   official taxonomy metadata (zero hardcoded product-domain keyword lists).
4. TaxonomyClient disables offline simulated fallback in production.
5. All 16 diverse categories (including a brand-new unseen category: Beekeeping
   Honey Extractor) onboard, score, filter, validate complete-product scope,
   and separate capabilities with ZERO source-code category dictionaries.
"""

from __future__ import annotations

import pytest

from artemis.ai.attribute_relevance import AttributeRelevanceEngine
from artemis.ebay.validator import ItemValidator
from backend.ebay.taxonomy_client import TaxonomyClient
from backend.filters.compatibility_resolver import CompatibilityResolver
from backend.filters.registry_store import RegistryStore

SIXTEEN_CATEGORIES = [
    ("Laptop", "177", "PC Laptops & Netbooks", "EBAY_US", "0", ["Brand", "RAM Size", "SSD Capacity", "Processor"], ["Brand", "RAM Size"], False),
    ("Smartphone", "9355", "Cell Phones & Smartphones", "EBAY_US", "0", ["Brand", "Storage Capacity", "Network", "Model"], ["Brand", "Storage Capacity"], False),
    ("Iron", "20620", "Irons", "EBAY_US", "0", ["Brand", "Soleplate Material", "Type", "Power"], ["Brand", "Soleplate Material"], False),
    ("Travel bag", "16080", "Luggage", "EBAY_GB", "3", ["Brand", "Material", "Luggage Type", "Capacity"], ["Brand", "Luggage Type"], False),
    ("Camera", "31388", "Digital Cameras", "EBAY_US", "0", ["Brand", "Maximum Resolution", "Lens Mount", "Sensor Type"], ["Brand", "Lens Mount"], False),
    ("Sofa", "38208", "Sofas, Armchairs & Couches", "EBAY_US", "0", ["Upholstery Fabric", "Seating Capacity", "Item Width"], ["Upholstery Fabric"], False),
    ("Furniture", "3199", "Dining Tables", "EBAY_DE", "77", ["Material", "Shape", "Item Length"], ["Material", "Shape"], False),
    ("Shoes", "15709", "Athletic Shoes", "EBAY_US", "0", ["Brand", "US Shoe Size", "Department", "Style"], ["Brand", "US Shoe Size"], False),
    ("Car parts", "33564", "Brake Pads", "EBAY_US", "0", ["Brand", "Placement on Vehicle", "Manufacturer Part Number"], ["Brand", "Placement on Vehicle"], True),
    ("Musical instruments", "3858", "Electric Guitars", "EBAY_US", "0", ["Brand", "Body Type", "String Configuration"], ["Brand", "Body Type"], False),
    ("Power tools", "631", "Cordless Drills", "EBAY_US", "0", ["Brand", "Voltage", "Battery Included", "Chuck Size"], ["Brand", "Voltage"], False),
    ("Refrigerator", "20713", "Refrigerators", "EBAY_US", "0", ["Brand", "Installation", "Number of Doors", "Capacity"], ["Brand", "Installation"], False),
    ("Printer", "1245", "Printers", "EBAY_US", "0", ["Brand", "Technology", "Output Type", "Connectivity"], ["Brand", "Technology"], False),
    ("Bicycle", "177831", "Bicycles", "EBAY_US", "0", ["Brand", "Wheel Size", "Frame Size", "Bike Type"], ["Brand", "Wheel Size"], False),
    ("Trading cards", "183454", "CCG Individual Cards", "EBAY_US", "0", ["Game", "Set", "Card Name", "Rarity"], ["Game", "Set"], False),
    ("Previously Unseen (Honey Extractor)", "185099", "Beekeeping Honey Extractors", "EBAY_US", "0", ["Frame Capacity", "Extractor Type", "Drum Material", "Drive Type"], ["Frame Capacity", "Drive Type"], False),
]


def test_p89_runtime_compatibility_resolver_seeds_zero_hardcoded_categories(tmp_path):
    """CompatibilityResolver() -> seed_default_matrix() must NOT insert hardcoded category_nodes or aspects."""
    reg = RegistryStore(db_path=str(tmp_path / "zero_seed.db"))
    resolver = CompatibilityResolver(store=reg)
    assert resolver is not None

    with reg._get_connection() as conn:
        cat_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM categories").fetchone()["cnt"]
        asp_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM category_aspects").fetchone()["cnt"]
        map_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM category_filter_map").fetchone()["cnt"]
        assert cat_cnt == 0, f"Expected 0 hardcoded categories at startup, got {cat_cnt}"
        assert asp_cnt == 0, f"Expected 0 hardcoded category aspects at startup, got {asp_cnt}"
        assert map_cnt == 0, f"Expected 0 hardcoded category_filter_map rows at startup, got {map_cnt}"

    # Global eBay Browse API contract filters (e.g. price, condition) must still be present
    price_cap = reg.get_capability("price", channel_id="browse_api", marketplace_id="EBAY_US")
    assert price_cap is not None and price_cap["support_status"] == "supported"


def test_p89_attribute_relevance_driven_by_taxonomy_metadata_not_product_regex():
    """AttributeRelevanceEngine derives MPN and dimension relevance purely from official taxonomy metadata."""
    # Unseen category where taxonomy marks MPN as REQUIRED and Item Width as RECOMMENDED
    unseen_taxonomy = [
        {"localizedAspectName": "Manufacturer Part Number", "aspectConstraint": {"aspectRequired": True, "aspectUsage": "RECOMMENDED"}},
        {"localizedAspectName": "Item Width", "aspectConstraint": {"aspectRequired": False, "aspectUsage": "RECOMMENDED"}},
        {"localizedAspectName": "Drum Material", "aspectConstraint": {"aspectRequired": False, "aspectUsage": "RECOMMENDED"}},
    ]
    mpn_req = AttributeRelevanceEngine.assess_attribute(
        "Manufacturer Part Number", product="unseen widget xyz", taxonomy_aspects=unseen_taxonomy
    )
    assert mpn_req.recommendation_status != "OMIT" and mpn_req.relevance_score >= 0.70

    width_rec = AttributeRelevanceEngine.assess_attribute(
        "Item Width", product="unseen widget xyz", taxonomy_aspects=unseen_taxonomy
    )
    assert width_rec.relevance_score >= 0.85

    # Another category where MPN and Item Width are OPTIONAL/absent -> suppressed automatically
    other_taxonomy = [
        {"localizedAspectName": "Soleplate Material", "aspectConstraint": {"aspectRequired": True, "aspectUsage": "RECOMMENDED"}},
        {"localizedAspectName": "Item Width", "aspectConstraint": {"aspectRequired": False, "aspectUsage": "OPTIONAL"}},
    ]
    mpn_opt = AttributeRelevanceEngine.assess_attribute(
        "MPN", product="unseen appliance abc", taxonomy_aspects=other_taxonomy
    )
    assert mpn_opt.recommendation_status == "OMIT" and mpn_opt.relevance_score == 0.0

    width_opt = AttributeRelevanceEngine.assess_attribute(
        "Item Width", product="unseen appliance abc", taxonomy_aspects=other_taxonomy
    )
    assert width_opt.relevance_score == 0.0


def test_p89_taxonomy_client_disables_simulated_offline_fallback_in_production(monkeypatch):
    """Production must never silently fall back to tests.simulated_taxonomy."""
    monkeypatch.setenv("ARTEMIS_ENV", "production")
    monkeypatch.setattr(TaxonomyClient, "_suggestion_cache", {})
    monkeypatch.setattr(TaxonomyClient, "_cached_suggestions", classmethod(lambda cls, m, q: None))

    # Force live API unavailable (no OAuth token)
    from artemis.ebay import auth as auth_mod
    monkeypatch.setattr(auth_mod.ebay_auth, "get_application_token_sync", lambda: None)

    res = TaxonomyClient.get_category_suggestions_sync("temperature", include_offline_fallback=True)
    assert res == [], "Simulated offline categories must never be returned in production"


def test_p89_sixteen_categories_including_unseen_e2e_universal_coverage(tmp_path):
    """All 16 categories (including brand-new Beekeeping Honey Extractor) onboard, score,
    separate capabilities honestly, and enforce complete-product scope with zero code edits."""
    reg = RegistryStore(db_path=str(tmp_path / "sixteen_e2e.db"))
    reg.seed_default_matrix()

    for label, cid, cname, mkt, tree_id, aspect_names, verified_browse, compat in SIXTEEN_CATEGORIES:
        tax_payload = [
            {"name": name, "required": (idx == 0), "values": [f"{name} Opt A", f"{name} Opt B"]}
            for idx, name in enumerate(aspect_names)
        ]
        browse_ref = {name: {f"{name} Opt A": 12} for name in verified_browse}

        summary = reg.learn_category_from_taxonomy(
            marketplace_id=mkt,
            category_tree_id=tree_id,
            category_tree_version="v125",
            category_id=cid,
            category_name=cname,
            taxonomy_aspects=tax_payload,
            browse_refinement_aspects=browse_ref,
            compatibility_supported=compat,
        )
        assert summary["taxonomy_aspect_count"] == len(aspect_names)
        assert set(summary["verified_browse_aspect_filters"]) == set(verified_browse)

        sep = reg.get_separated_category_filters(mkt, cid, category_tree_id=tree_id)
        assert {a["aspect_name"] for a in sep["taxonomy_aspects"]} == set(aspect_names)
        assert {a["canonical_name"] for a in sep["browse_aspect_filters"]} == set(verified_browse)
        unverified_expected = set(aspect_names) - set(verified_browse)
        assert unverified_expected.issubset({a["canonical_name"] for a in sep["unverified_or_unsupported"]})

        # Relevance engine scores the category's own required aspect high and rejects unrelated aspect
        official_tax = [
            {"localizedAspectName": name, "aspectConstraint": {"aspectRequired": (idx == 0), "aspectUsage": "RECOMMENDED"}}
            for idx, name in enumerate(aspect_names)
        ]
        primary_assess = AttributeRelevanceEngine.assess_attribute(
            aspect_names[0], product=label, category_id=cid, taxonomy_aspects=official_tax
        )
        assert primary_assess.relevance_score >= 0.65

        unrelated_assess = AttributeRelevanceEngine.assess_attribute(
            "Unrelated Bogus Attribute", product=label, category_id=cid, taxonomy_aspects=official_tax
        )
        assert unrelated_assess.relevance_score <= 0.10

        # Complete-product scope protection: replacement part rejected for complete-product query
        if label != "Car parts":
            req_scope = ItemValidator.classify_requested_scope(f"I want to buy a {label}")
            assert req_scope == "complete"
            part_scope = ItemValidator.classify_listing_scope(f"Replacement Part Only for {label}", "")
            assert part_scope in ("component", "component_or_part", "accessory")


def test_p89_unified_aspect_compiler_all_field_filters_currency_sorts_and_toggles(monkeypatch):
    """Unified AspectCompiler.compile_with_report compiles all Browse API field filters,
    infers marketplace currency, handles full sort modes, detects ambiguous aspects,
    and reports UI-only / unsupported toggles honestly."""
    from artemis.ebay.aspect_compiler import AspectCompiler
    from backend.ebay.aspect_discovery import AspectDiscovery
    from backend.filters.filter_recommender import FilterRecommender

    mock_tax = [
        {"localizedAspectName": "Storage Type", "aspectValues": [{"localizedValue": "SSD"}, {"localizedValue": "HDD"}]},
        {"localizedAspectName": "Storage Capacity", "aspectValues": [{"localizedValue": "512 GB"}, {"localizedValue": "1 TB"}]},
        {"localizedAspectName": "Brand", "aspectValues": [{"localizedValue": "Nike"}, {"localizedValue": "Adidas"}]},
    ]
    monkeypatch.setattr(AspectDiscovery, "get_aspects_for_category_sync", classmethod(lambda cls, cid: mock_tax))

    out = AspectCompiler.compile_with_report({
        "search_query": "Nike running shoes",
        "category_id": "15709",
        "marketplace": "EBAY_GB",
        "price_max": 500,  # currency omitted -> must infer GBP from EBAY_GB!
        "buying_option": ["FIXED_PRICE", "BEST_OFFER"],
        "sellers": "official_store",
        "exclude_sellers": "bad_seller",
        "delivery_country": "GB",
        "delivery_postal_code": "SW1A 1AA",
        "item_location": "UK",
        "pickup_radius": 25,
        "charity_only": True,
        "priority_listing": True,
        "authenticity_guarantee": True,
        "ebay_plus": True,
        "seller_account_types": "BUSINESS",
        "search_in_description": True,
        "exclude_category_ids": ["9999"],
        "payment_methods": "PAYPAL",
        "sort": "ending_soonest",
        # Unsupported / UI-only toggles
        "sold_items": True,
        "free_returns": True,
        "authorized_seller": True,
        # Ambiguous aspect name ("Storage" matches both Storage Type & Storage Capacity)
        "aspect_filters": {"Brand": ["Nike"], "Storage": ["512 GB"]},
    })
    params = out["params"]
    statuses = {s["filter_id"]: s for s in out["filter_statuses"]}

    f_str = params["filter"]
    assert "price:[..500],priceCurrency:GBP" in f_str
    assert "buyingOptions:{FIXED_PRICE|BEST_OFFER}" in f_str
    assert "sellers:{official_store}" in f_str
    assert "excludeSellers:{bad_seller}" in f_str
    assert "deliveryCountry:GB" in f_str
    assert "deliveryPostalCode:SW1A 1AA" in f_str
    assert "itemLocationCountry:GB" in f_str
    assert "pickupRadius:25,pickupRadiusUnit:mi" in f_str
    assert "charityOnly:true" in f_str
    assert "priorityListing:{true}" in f_str
    assert "qualifiedPrograms:{AUTHENTICITY_GUARANTEE|EBAY_PLUS}" in f_str
    assert "sellerAccountTypes:{BUSINESS}" in f_str
    assert "searchInDescription:true" in f_str
    assert "excludeCategoryIds:{9999}" in f_str
    assert "paymentMethods:{PAYPAL}" in f_str
    assert params["sort"] == "endingSoonest"

    # Exact aspect Brand compiled; ambiguous Storage NOT blindly compiled into wrong aspect
    assert "Brand:{Nike}" in params["aspect_filter"]
    assert "Storage Type" not in params["aspect_filter"]
    assert "Storage Capacity" not in params["aspect_filter"]
    assert statuses["aspect:Storage"]["status"] == "AMBIGUOUS"

    # Unsupported / UI-only toggles reported honestly (never falsely COMPILED)
    assert statuses["sold_items"]["status"] == "UNSUPPORTED"
    assert statuses["sold_items"]["capability"] == "UNSUPPORTED_IN_BROWSE_SEARCH"
    assert statuses["free_returns"]["status"] == "PENDING"
    assert statuses["free_returns"]["capability"] == "UI_ONLY"
    assert statuses["authorized_seller"]["status"] == "PENDING"

    # FilterRecommender must NOT fabricate Top Rated Seller pill without evidence
    rec = FilterRecommender.recommend(merged_filters=[], active_constraints={}, search_query="shoes")
    assert "Top Rated Seller" not in rec["high_priority_pills"]
    assert "Free Shipping" not in rec["high_priority_pills"]
