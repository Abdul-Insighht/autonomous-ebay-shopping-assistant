"""Phase 8.8 — Universal Dynamic eBay Category Intelligence & 10-Category Onboarding Tests.

Verifies that ARTEMIS dynamically onboards and separates filter intelligence for
10 diverse eBay categories (including a previously unseen category) with ZERO
hardcoded category-to-filter maps or fixed universal USD price bands.
"""

from __future__ import annotations

import json
import pytest

from backend.filters.filter_relational_mapper import FilterRelationalMapper
from backend.filters.registry_store import RegistryStore

TEN_CATEGORIES = [
    {
        "label": "Laptop",
        "marketplace_id": "EBAY_US",
        "category_tree_id": "0",
        "category_tree_version": "v122",
        "category_id": "177",
        "category_name": "PC Laptops & Netbooks",
        "taxonomy_aspects": [
            {"name": "Brand", "required": True, "values": ["HP", "Dell", "Lenovo", "Apple"]},
            {"name": "RAM Size", "required": False, "values": ["8 GB", "16 GB", "32 GB"]},
            {"name": "SSD Capacity", "required": False, "values": ["256 GB", "512 GB", "1 TB"]},
            {"name": "Processor", "required": False, "values": ["Intel Core i7", "AMD Ryzen 7"]},
            {"name": "Release Year", "required": False, "values": ["2024", "2025"]},  # taxonomy-only
        ],
        "browse_refinements": {"Brand": {"HP": 40}, "RAM Size": {"16 GB": 25}, "SSD Capacity": {"512 GB": 22}, "Processor": {"Intel Core i7": 18}},
        "compatibility_supported": False,
        "forbidden_aspects": {"Soleplate Material", "Luggage Type", "Lens Mount", "Wheel Head Diameter"},
    },
    {
        "label": "Electric iron",
        "marketplace_id": "EBAY_US",
        "category_tree_id": "0",
        "category_tree_version": "v122",
        "category_id": "20620",
        "category_name": "Irons",
        "taxonomy_aspects": [
            {"name": "Brand", "required": True, "values": ["Rowenta", "Philips", "Black+Decker"]},
            {"name": "Soleplate Material", "required": False, "values": ["Ceramic", "Stainless Steel", "Titanium"]},
            {"name": "Type", "required": False, "values": ["Steam Iron", "Dry Iron", "Travel Iron"]},
            {"name": "Power", "required": False, "values": ["1200 W", "1700 W", "1800 W"]},
            {"name": "Cord Type", "required": False, "values": ["Corded", "Cordless"]},  # taxonomy-only
        ],
        "browse_refinements": {"Brand": {"Rowenta": 19}, "Soleplate Material": {"Ceramic": 14}, "Type": {"Steam Iron": 30}},
        "compatibility_supported": False,
        "forbidden_aspects": {"RAM Size", "Shoe Size", "Author", "Lens Mount"},
    },
    {
        "label": "Travel bag",
        "marketplace_id": "EBAY_GB",
        "category_tree_id": "3",
        "category_tree_version": "v98",
        "category_id": "16080",
        "category_name": "Luggage",
        "taxonomy_aspects": [
            {"name": "Brand", "required": True, "values": ["Samsonite", "Osprey", "Tumi"]},
            {"name": "Material", "required": False, "values": ["Polycarbonate", "Nylon", "Canvas"]},
            {"name": "Luggage Type", "required": False, "values": ["Carry-On", "Duffel", "Backpack"]},
            {"name": "Capacity", "required": False, "values": ["40L", "60L", "90L"]},
            {"name": "Lock Type", "required": False, "values": ["TSA Lock"]},  # taxonomy-only
        ],
        "browse_refinements": {"Brand": {"Samsonite": 25}, "Material": {"Polycarbonate": 18}, "Luggage Type": {"Carry-On": 21}},
        "compatibility_supported": False,
        "forbidden_aspects": {"Soleplate Material", "RAM Size", "BTU Cooling Rating"},
    },
    {
        "label": "Camera",
        "marketplace_id": "EBAY_US",
        "category_tree_id": "0",
        "category_tree_version": "v122",
        "category_id": "31388",
        "category_name": "Digital Cameras",
        "taxonomy_aspects": [
            {"name": "Brand", "required": True, "values": ["Sony", "Canon", "Nikon", "Fujifilm"]},
            {"name": "Maximum Resolution", "required": False, "values": ["24.2 MP", "33.0 MP", "45.7 MP"]},
            {"name": "Lens Mount", "required": False, "values": ["Sony E", "Canon RF", "Nikon Z"]},
            {"name": "Sensor Type", "required": False, "values": ["Full Frame", "APS-C"]},
        ],
        "browse_refinements": {"Brand": {"Sony": 35}, "Maximum Resolution": {"24.2 MP": 20}, "Lens Mount": {"Sony E": 18}},
        "compatibility_supported": False,
        "forbidden_aspects": {"Soleplate Material", "Luggage Type", "Seating Capacity"},
    },
    {
        "label": "Sofa",
        "marketplace_id": "EBAY_US",
        "category_tree_id": "0",
        "category_tree_version": "v122",
        "category_id": "38208",
        "category_name": "Sofas, Armchairs & Couches",
        "taxonomy_aspects": [
            {"name": "Upholstery Fabric", "required": False, "values": ["Leather", "Velvet", "Linen"]},
            {"name": "Seating Capacity", "required": False, "values": ["2", "3", "4"]},
            {"name": "Room", "required": False, "values": ["Living Room", "Home Office"]},
        ],
        "browse_refinements": {"Upholstery Fabric": {"Leather": 15}, "Seating Capacity": {"3": 20}},
        "compatibility_supported": False,
        "forbidden_aspects": {"RAM Size", "Lens Mount", "Soleplate Material"},
    },
    {
        "label": "Running shoes",
        "marketplace_id": "EBAY_US",
        "category_tree_id": "0",
        "category_tree_version": "v122",
        "category_id": "15709",
        "category_name": "Athletic Shoes",
        "taxonomy_aspects": [
            {"name": "Brand", "required": True, "values": ["Nike", "Brooks", "ASICS", "Hoka"]},
            {"name": "US Shoe Size", "required": True, "values": ["9", "10", "10.5", "11"]},
            {"name": "Department", "required": True, "values": ["Men", "Women", "Unisex"]},
            {"name": "Performance/Activity", "required": False, "values": ["Running & Jogging"]},
        ],
        "browse_refinements": {"Brand": {"Nike": 50}, "US Shoe Size": {"10": 32}, "Department": {"Men": 44}},
        "compatibility_supported": False,
        "forbidden_aspects": {"RAM Size", "Seating Capacity", "Soleplate Material"},
    },
    {
        "label": "Car parts",
        "marketplace_id": "EBAY_US",
        "category_tree_id": "0",
        "category_tree_version": "v122",
        "category_id": "33564",
        "category_name": "Brake Pads",
        "taxonomy_aspects": [
            {"name": "Brand", "required": True, "values": ["Brembo", "Bosch", "Akebono"]},
            {"name": "Placement on Vehicle", "required": False, "values": ["Front", "Rear"]},
            {"name": "Material", "required": False, "values": ["Ceramic", "Semi-Metallic"]},
        ],
        "browse_refinements": {"Brand": {"Brembo": 22}, "Placement on Vehicle": {"Front": 30}},
        "compatibility_supported": True,
        "forbidden_aspects": {"US Shoe Size", "Seating Capacity", "Lens Mount"},
    },
    {
        "label": "Musical instruments",
        "marketplace_id": "EBAY_US",
        "category_tree_id": "0",
        "category_tree_version": "v122",
        "category_id": "3858",
        "category_name": "Electric Guitars",
        "taxonomy_aspects": [
            {"name": "Brand", "required": True, "values": ["Fender", "Gibson", "Ibanez"]},
            {"name": "Body Type", "required": False, "values": ["Solid", "Semi-Hollow"]},
            {"name": "String Configuration", "required": False, "values": ["6 String", "7 String"]},
            {"name": "Handedness", "required": False, "values": ["Right-Handed", "Left-Handed"]},
        ],
        "browse_refinements": {"Brand": {"Fender": 40}, "Body Type": {"Solid": 33}, "String Configuration": {"6 String": 45}},
        "compatibility_supported": False,
        "forbidden_aspects": {"Soleplate Material", "Placement on Vehicle", "RAM Size"},
    },
    {
        "label": "Furniture",
        "marketplace_id": "EBAY_DE",
        "category_tree_id": "77",
        "category_tree_version": "v110",
        "category_id": "3199",
        "category_name": "Dining Tables",
        "taxonomy_aspects": [
            {"name": "Material", "required": False, "values": ["Solid Oak", "Walnut", "Glass"]},
            {"name": "Shape", "required": False, "values": ["Rectangular", "Round"]},
            {"name": "Item Length", "required": False, "values": ["160 cm", "200 cm"]},
        ],
        "browse_refinements": {"Material": {"Solid Oak": 16}, "Shape": {"Rectangular": 24}},
        "compatibility_supported": False,
        "forbidden_aspects": {"RAM Size", "String Configuration", "US Shoe Size"},
    },
    {
        "label": "Previously unseen eBay category (Pottery Wheels)",
        "marketplace_id": "EBAY_US",
        "category_tree_id": "0",
        "category_tree_version": "v122",
        "category_id": "181054",
        "category_name": "Pottery Wheels & Kilns",
        "taxonomy_aspects": [
            {"name": "Brand", "required": True, "values": ["Shimpo", "Brent", "Speedball"]},
            {"name": "Wheel Head Diameter", "required": False, "values": ["12 in", "14 in"]},
            {"name": "Motor Power", "required": False, "values": ["1/3 HP", "1/2 HP", "1 HP"]},
            {"name": "Control Type", "required": False, "values": ["Foot Pedal"]},  # taxonomy-only
        ],
        "browse_refinements": {"Brand": {"Shimpo": 9}, "Wheel Head Diameter": {"14 in": 7}},
        "compatibility_supported": False,
        "forbidden_aspects": {"RAM Size", "Soleplate Material", "US Shoe Size", "Lens Mount"},
    },
]


def test_p88_ten_categories_dynamic_onboarding_and_filter_separation(tmp_path):
    """All 10 categories (including unseen Pottery Wheels) onboard dynamically with
    strict filter separation and zero cross-category attribute leakage."""
    reg = RegistryStore(db_path=str(tmp_path / "universal_p88.db"))
    # Seed ONLY universal eBay protocol capabilities (no hardcoded category_filter_map!)
    reg.relational_mapper.seed_relational_data(include_bootstrap_category_seeds=False)

    with reg._get_connection() as conn:
        pre_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM category_filter_map").fetchone()["cnt"]
        assert pre_cnt == 0, "category_filter_map must start empty without hardcoded category seeds"

    # Dynamically onboard all 10 categories without any hardcoded Python category dictionaries
    for spec in TEN_CATEGORIES:
        summary = reg.learn_category_from_taxonomy(
            marketplace_id=spec["marketplace_id"],
            category_tree_id=spec["category_tree_id"],
            category_tree_version=spec["category_tree_version"],
            category_id=spec["category_id"],
            category_name=spec["category_name"],
            taxonomy_aspects=spec["taxonomy_aspects"],
            browse_refinement_aspects=spec["browse_refinements"],
            compatibility_supported=spec["compatibility_supported"],
        )
        assert summary["taxonomy_aspect_count"] == len(spec["taxonomy_aspects"])
        assert set(summary["verified_browse_aspect_filters"]) == set(spec["browse_refinements"].keys())

        separated = reg.get_separated_category_filters(
            marketplace_id=spec["marketplace_id"],
            category_id=spec["category_id"],
            category_tree_id=spec["category_tree_id"],
        )
        tax_names = {a["aspect_name"] for a in separated["taxonomy_aspects"]}
        browse_aspect_names = {a["canonical_name"] for a in separated["browse_aspect_filters"]}
        unverified_names = {a["canonical_name"] for a in separated["unverified_or_unsupported"]}

        # 1. All taxonomy aspects stored
        assert tax_names == {a["name"] for a in spec["taxonomy_aspects"]}
        # 2. Browse aspect filters contain ONLY verified refinements (never taxonomy-only unverified aspects)
        assert browse_aspect_names == set(spec["browse_refinements"].keys())
        expected_unverified = tax_names - browse_aspect_names
        assert expected_unverified.issubset(unverified_names)
        # 3. Compatibility filter separated cleanly (present for Car parts only)
        if spec["compatibility_supported"]:
            assert any(c["filter_id"] == "compatibility_filter" for c in separated["compatibility_filters"])
        else:
            assert separated["compatibility_filters"] == []
        # 4. UI-only controls separated from Browse API filters
        ui_ids = {u["filter_id"] for u in separated["ui_only_controls"]}
        assert "sold_items" in ui_ids and "completed_items" in ui_ids
        # 5. Zero cross-category attribute leakage
        assert tax_names.isdisjoint(spec["forbidden_aspects"])


def test_p88_incomplete_refresh_preserves_verified_aspect_values(tmp_path):
    """Refreshing a category with empty aspect values must never overwrite verified values."""
    reg = RegistryStore(db_path=str(tmp_path / "preserve_p88.db"))
    reg.learn_category_from_taxonomy(
        marketplace_id="EBAY_US",
        category_id="181054",
        category_name="Pottery Wheels & Kilns",
        taxonomy_aspects=[{"name": "Wheel Head Diameter", "values": ["12 in", "14 in"]}],
        browse_refinement_aspects={"Wheel Head Diameter": {"14 in": 5}},
    )

    # Incomplete refresh with empty values list
    refresh = reg.learn_category_from_taxonomy(
        marketplace_id="EBAY_US",
        category_id="181054",
        category_name="Pottery Wheels & Kilns",
        taxonomy_aspects=[{"name": "Wheel Head Diameter", "values": []}],
        browse_refinement_aspects={},
    )
    assert refresh["preserved_existing_values_count"] == 1

    separated = reg.get_separated_category_filters("EBAY_US", "181054")
    vals = json.loads(separated["taxonomy_aspects"][0]["values_metadata"])
    assert "12 in" in vals and "14 in" in vals


def test_p88_idempotent_seeding_works_even_on_non_empty_tables(tmp_path):
    """Idempotent seed_relational_data() adds missing API capabilities even if table already has rows."""
    reg = RegistryStore(db_path=str(tmp_path / "idempotent_p88.db"))
    with reg._get_connection() as conn:
        # Insert 1 custom row first so COUNT(*) != 0
        conn.execute(
            "INSERT INTO api_capabilities (id, filter_id, canonical_name, endpoint, http_method, "
            "parameter_name, is_supported, support_mode, verification_status, last_verified_at) "
            "VALUES ('c1', 'custom_test', 'Custom', '/buy/browse/v1/item_summary/search', 'GET', 'filter', 1, 'native', 'passed', '2026-01-01')"
        )
        conn.commit()

    # Old `cnt == 0` guard would have skipped all 20 canonical API capabilities; idempotent upsert populates them!
    reg.relational_mapper.seed_relational_data()
    reg.relational_mapper.seed_relational_data()  # second call must not duplicate
    with reg._get_connection() as conn:
        price_cnt = conn.execute(
            "SELECT COUNT(*) AS cnt FROM api_capabilities WHERE filter_id = 'price'"
        ).fetchone()["cnt"]
        assert price_cnt == 1


def test_p88_dynamic_price_intelligence_respects_category_currency_and_evidence():
    """Dynamic price bands adapt to category + currency and refuse to invent ranges on insufficient evidence."""
    # Insufficient evidence (< 3 listings) -> never invent fixed USD bands
    low_ev = FilterRelationalMapper.compute_dynamic_price_bands(
        [45.0, 60.0], category_id="20620", marketplace_id="EBAY_DE", currency="EUR", condition="NEW"
    )
    assert low_ev["sufficient_evidence"] is False
    assert low_ev["bands"] == []

    # Electric Irons in EUR vs Laptops in USD produce completely different real bands
    iron_eur = FilterRelationalMapper.compute_dynamic_price_bands(
        [22.0, 29.0, 38.0, 49.0, 65.0, 89.0],
        category_id="20620",
        marketplace_id="EBAY_DE",
        currency="EUR",
        condition="NEW",
    )
    laptop_usd = FilterRelationalMapper.compute_dynamic_price_bands(
        [350.0, 499.0, 699.0, 899.0, 1299.0, 1899.0],
        category_id="177",
        marketplace_id="EBAY_US",
        currency="USD",
        condition="NEW",
    )
    assert iron_eur["sufficient_evidence"] is True and iron_eur["currency"] == "EUR"
    assert laptop_usd["sufficient_evidence"] is True and laptop_usd["currency"] == "USD"
    assert iron_eur["median"] < 60.0
    assert laptop_usd["median"] > 600.0
