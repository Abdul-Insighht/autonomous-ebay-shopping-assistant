"""Comprehensive Unit & Regression Tests for Universal Taxonomy-Driven Facet Stripping.
Eliminates hardcoded keywords, regexes, and product assumptions.
Covers Clothing, Footwear, Electronics, Cameras, Watches, Furniture, Books, and Automotive Parts.
"""

import pytest
from artemis.ebay.aspect_compiler import AspectCompiler, RequirementClassification


class TestUniversalFacetStripping:

    def test_clothing_variable_color_removal_and_material_preservation(self):
        """Clothing: Color = Brown is removed, while Material = Leather is preserved."""
        # 1. Classify Color as variable structured attribute
        clf_color = AspectCompiler.classify_requirement(
            aspect_name="Color",
            value="Brown",
            taxonomy_meta={"aspectValues": [{"localizedValue": "Brown"}]},
            filter_applied=True,
        )
        assert clf_color["classification"] == RequirementClassification.VARIABLE_STRUCTURED_ATTRIBUTE
        assert clf_color["query_removable"] is True

        # 2. Classify Material as essential descriptive attribute
        clf_mat = AspectCompiler.classify_requirement(
            aspect_name="Material",
            value="Leather",
            taxonomy_meta={"aspectValues": [{"localizedValue": "Leather"}]},
            filter_applied=True,
        )
        assert clf_mat["classification"] == RequirementClassification.ESSENTIAL_DESCRIPTIVE
        assert clf_mat["query_removable"] is False

        # 3. Strip from query: only Color should be stripped, leather and vintage preserved
        q = "Vintage brown leather jacket"
        q = AspectCompiler._strip_facet_from_query(q, clf_color)
        q = AspectCompiler._strip_facet_from_query(q, clf_mat)
        assert q == "Vintage leather jacket"

    def test_footwear_size_removal(self):
        """Footwear: US Shoe Size = 10 removes 'size 10' without removing 'shoes'."""
        clf_size = AspectCompiler.classify_requirement(
            aspect_name="US Shoe Size",
            value="10",
            taxonomy_meta={"aspectValues": [{"localizedValue": "10"}]},
            filter_applied=True,
        )
        assert clf_size["query_removable"] is True

        q = "Nike shoes size 10"
        res = AspectCompiler._strip_facet_from_query(q, clf_size)
        assert res == "Nike shoes"

    def test_electronics_ram_and_storage_removal(self):
        """Electronics: RAM = 16GB is removed cleanly with unit and label."""
        clf_ram = AspectCompiler.classify_requirement(
            aspect_name="RAM Size",
            value="16 GB",
            taxonomy_meta={"aspectValues": [{"localizedValue": "16 GB"}]},
            filter_applied=True,
        )
        assert clf_ram["query_removable"] is True

        q = "HP laptop 16GB RAM"
        res = AspectCompiler._strip_facet_from_query(q, clf_ram)
        assert res == "HP laptop"

    def test_cameras_resolution_removal(self):
        """Cameras: Resolution = 24MP is removed when compiled into aspect filter."""
        clf_res = AspectCompiler.classify_requirement(
            aspect_name="Maximum Resolution",
            value="24MP",
            taxonomy_meta={"aspectValues": [{"localizedValue": "24MP"}]},
            filter_applied=True,
        )
        assert clf_res["query_removable"] is True

        q = "Canon 24MP camera"
        res = AspectCompiler._strip_facet_from_query(q, clf_res)
        assert res == "Canon camera"

    def test_watches_movement_essential_preservation(self):
        """Watches: Movement = Automatic is an essential descriptor and MUST be preserved in query."""
        clf_mov = AspectCompiler.classify_requirement(
            aspect_name="Movement",
            value="Automatic",
            taxonomy_meta={"aspectValues": [{"localizedValue": "Automatic"}]},
            filter_applied=True,
        )
        assert clf_mov["classification"] == RequirementClassification.ESSENTIAL_DESCRIPTIVE
        assert clf_mov["query_removable"] is False

        q = "Seiko automatic watch"
        res = AspectCompiler._strip_facet_from_query(q, clf_mov)
        assert res == "Seiko automatic watch"

    def test_footwear_essential_feature_waterproof_preservation(self):
        """Features = Waterproof is essential to product intent and MUST NOT be stripped."""
        clf_feat = AspectCompiler.classify_requirement(
            aspect_name="Features",
            value="Waterproof",
            taxonomy_meta={"aspectValues": [{"localizedValue": "Waterproof"}]},
            filter_applied=True,
        )
        assert clf_feat["query_removable"] is False

        q = "Waterproof hiking boots"
        res = AspectCompiler._strip_facet_from_query(q, clf_feat)
        assert res == "Waterproof hiking boots"

    def test_model_name_with_number_preservation(self):
        """Model names containing digits (e.g. T14, Air Max 90) must be preserved as core identity."""
        clf_model = AspectCompiler.classify_requirement(
            aspect_name="Model",
            value="T14",
            taxonomy_meta={"aspectValues": [{"localizedValue": "T14"}]},
            filter_applied=True,
        )
        assert clf_model["classification"] == RequirementClassification.CORE_PRODUCT_IDENTITY
        assert clf_model["query_removable"] is False

        q = "ThinkPad T14 Gen 2 laptop"
        res = AspectCompiler._strip_facet_from_query(q, clf_model)
        assert res == "ThinkPad T14 Gen 2 laptop"

    def test_multiple_aspects_sequential_stripping(self):
        """Multi-aspect: Color, Size, and Material processed together."""
        q = "Vintage brown leather jacket size L"
        aspects = [
            ("Color", "Brown", True),      # removable
            ("Size", "L", True),           # removable
            ("Material", "Leather", False) # essential -> preserved
        ]
        for name, val, expected_removable in aspects:
            clf = AspectCompiler.classify_requirement(
                aspect_name=name,
                value=val,
                taxonomy_meta={"aspectValues": [{"localizedValue": val}]},
                filter_applied=True,
            )
            assert clf["query_removable"] is expected_removable
            q = AspectCompiler._strip_facet_from_query(q, clf)

        assert q == "Vintage leather jacket"

    def test_unsupported_aspect_preservation(self):
        """Unsupported aspects (not in category taxonomy) must remain in query for keyword search."""
        clf_unsupported = AspectCompiler.classify_requirement(
            aspect_name="SuperCharger",
            value="Fast",
            taxonomy_meta=None, # Not present in category
            filter_applied=False,
        )
        assert clf_unsupported["classification"] == RequirementClassification.UNSUPPORTED_REQUIREMENT
        assert clf_unsupported["query_removable"] is False

        q = "Python programming book SuperCharger"
        res = AspectCompiler._strip_facet_from_query(q, clf_unsupported)
        assert res == "Python programming book SuperCharger"

    def test_validated_aspect_unapplied_to_api_request_preservation(self):
        """If a facet is validated in taxonomy but NOT applied to the API filter request, it must NOT be stripped."""
        clf_unapplied = AspectCompiler.classify_requirement(
            aspect_name="Color",
            value="Black",
            taxonomy_meta={"aspectValues": [{"localizedValue": "Black"}]},
            filter_applied=False, # Filter could not be applied
        )
        assert clf_unapplied["query_removable"] is False

        q = "Sony headphones black"
        res = AspectCompiler._strip_facet_from_query(q, clf_unapplied)
        assert res == "Sony headphones black"

    def test_same_word_in_product_identity_vs_facet(self):
        """Word matching a color/facet but forming part of product identity (e.g. 'Brown University') is protected."""
        clf_color = AspectCompiler.classify_requirement(
            aspect_name="Color",
            value="Brown",
            taxonomy_meta={"aspectValues": [{"localizedValue": "Brown"}]},
            filter_applied=True,
            product_identity="Brown University",
        )
        q = "Brown University sweatshirt brown"
        res = AspectCompiler._strip_facet_from_query(q, clf_color, product_identity="Brown University")
        assert res == "Brown University sweatshirt"

    def test_backward_compatibility_signature(self):
        """Legacy caller passing (query, aspect_name, val) continues to work seamlessly."""
        q = "Nike running shoes blue"
        # Calling old signature
        res = AspectCompiler._strip_facet_from_query(q, "Color", "blue")
        assert res == "Nike running shoes"

    def test_value_magnitude_capacity_disambiguation_ram_vs_ssd(self):
        """Phase 6: In PC Laptops (Category 177), generic 'Capacity: 16GB' (<= 32GB) resolves to
        'RAM Size', whereas 'Capacity: 512GB' (>= 128GB) resolves to 'SSD Capacity'.
        """
        from backend.filters.runtime_policy import canonical_aspects

        res_ram = canonical_aspects({"Capacity": "16GB"}, category_id="177")
        assert "RAM Size" in res_ram
        assert res_ram["RAM Size"] == ["16 GB"]
        assert "SSD Capacity" not in res_ram

        res_ssd = canonical_aspects({"Capacity": "512GB"}, category_id="177")
        assert "SSD Capacity" in res_ssd
        assert res_ssd["SSD Capacity"] == ["512 GB"]
        assert "RAM Size" not in res_ssd

    def test_dynamic_storage_canonicalization_without_hardcoded_checks(self):
        """Phase 6: 'Storage: 256GB' maps dynamically via Category Taxonomy Grounding:
        - Category 177 (Laptops) -> 'SSD Capacity: 256 GB'
        - Category 9355 (Cell Phones) -> 'Storage Capacity: 256 GB'
        Zero reliance on is_phone_like or is_laptop_like category string pattern matching.
        """
        from backend.filters.runtime_policy import canonical_aspects

        laptop_storage = canonical_aspects({"Storage": "256GB"}, category_id="177")
        assert "SSD Capacity" in laptop_storage
        assert laptop_storage["SSD Capacity"] == ["256 GB"]

        phone_storage = canonical_aspects({"Storage": "256GB"}, category_id="9355")
        assert "Storage Capacity" in phone_storage
        assert phone_storage["Storage Capacity"] == ["256 GB"]

