"""
Unit tests for Inventory-Grounded Adaptive Aspect Engine.
Verifies category-agnostic behavior, zero hardcoding, Shannon entropy,
and multi-tier value categorization across diverse product domains.
"""

import pytest
from artemis.ai.aspect_engine import AspectEngine, AspectDiscoveryResult, PrioritizedAspect


def test_administrative_noise_filtering():
    """Verifies that non-shopping catalog metadata is strictly excluded."""
    assert AspectEngine.is_administrative_noise("UPC") is True
    assert AspectEngine.is_administrative_noise("MPN") is True
    assert AspectEngine.is_administrative_noise("California Prop 65 Warning") is True
    assert AspectEngine.is_administrative_noise("Country/Region of Manufacture") is True
    assert AspectEngine.is_administrative_noise("Custom Bundle") is True
    assert AspectEngine.is_administrative_noise("Unit Quantity") is True

    # Valid product aspects should not be considered noise
    assert AspectEngine.is_administrative_noise("RAM Size") is False
    assert AspectEngine.is_administrative_noise("US Shoe Size") is False
    assert AspectEngine.is_administrative_noise("Case Size") is False
    assert AspectEngine.is_administrative_noise("Cushioning Level") is False
    assert AspectEngine.is_administrative_noise("Focal Length") is False


def test_entropy_calculation():
    """Verifies Shannon entropy and discrimination power."""
    # Balanced distribution: high entropy
    balanced = {"16 GB": 50, "32 GB": 45, "8 GB": 48}
    raw_ent, norm_ent = AspectEngine.calculate_entropy(balanced)
    assert norm_ent > 0.85

    # Skewed distribution: lower entropy
    skewed = {"16 GB": 99, "32 GB": 1}
    raw_ent_skew, norm_ent_skew = AspectEngine.calculate_entropy(skewed)
    assert norm_ent_skew < norm_ent


def test_laptop_domain_aspect_prioritization():
    """Tests laptop discovery without any hardcoded laptop rules."""
    search_evidence = {
        "aspect_distributions": {
            "RAM Size": {"16 GB": 42, "8 GB": 18, "32 GB": 15},
            "SSD Capacity": {"512 GB": 48, "256 GB": 20, "1 TB": 12},
            "California Prop 65": {"Warning": 50},  # Noise to be filtered
            "UPC": {"194252123456": 10},  # Noise to be filtered
            "Color": {"Black": 30, "Silver": 25, "Grey": 15},
        }
    }
    items = [{"localizedAspects": [{"name": "RAM Size", "value": "16 GB"}]}]

    result = AspectEngine.discover_and_prioritize(
        target_product="laptop",
        search_evidence=search_evidence,
        items=items,
        purpose="software engineering",
        budget=500.0,
    )

    assert isinstance(result, AspectDiscoveryResult)
    assert result.primary_aspect is not None
    # Noise aspects must be rejected
    disc_names = [result.primary_aspect.aspect_name] + [a.aspect_name for a in result.secondary_aspects]
    assert "UPC" not in disc_names
    assert "California Prop 65" not in disc_names

    # Recommended value must be set
    assert result.primary_aspect.recommended_value is not None
    assert result.primary_aspect.recommendation_reason is not None

    # Interactive chips must be present
    assert len(result.interactive_chips) > 0
    assert any(c.get("is_recommended") for c in result.interactive_chips)

    # Spoken guidance must be concise (max 2 sentences)
    spoken = result.concise_spoken_guidance
    sentences = [s.strip() for s in spoken.split(".") if s.strip()]
    assert len(sentences) <= 2
    assert "software engineering" in spoken.lower()


def test_running_shoes_domain_aspect_prioritization():
    """Tests shoes category to verify true category-agnostic behavior."""
    search_evidence = {
        "aspect_distributions": {
            "US Shoe Size": {"9": 40, "10": 65, "10.5": 50, "11": 35},
            "Cushioning Level": {"Moderate": 55, "Maximum": 42, "Barefoot": 8},
            "MPN": {"NK12345": 20},  # Noise
        }
    }

    result = AspectEngine.discover_and_prioritize(
        target_product="running shoes",
        search_evidence=search_evidence,
        items=[],
        purpose="daily road running",
        budget=100.0,
    )

    assert result.primary_aspect is not None
    assert "MPN" not in [result.primary_aspect.aspect_name]
    assert len(result.interactive_chips) >= 2
    assert "daily road running" in result.concise_spoken_guidance.lower()


def test_smartwatch_domain_aspect_prioritization():
    """Tests smartwatch category without any wearable-specific code."""
    search_evidence = {
        "aspect_distributions": {
            "Case Size": {"40 mm": 35, "44 mm": 50, "41 mm": 42},
            "Network": {"GPS": 70, "GPS + Cellular": 30},
        }
    }

    result = AspectEngine.discover_and_prioritize(
        target_product="apple watch",
        search_evidence=search_evidence,
        items=[],
        purpose="casual daily use",
        budget=250.0,
    )

    assert result.primary_aspect is not None
    assert result.primary_aspect.recommended_value in ("40 mm", "41 mm", "44 mm")
    assert result.concise_spoken_guidance != ""


def test_purpose_aware_demanding_vs_casual_recommendations():
    """Verifies that the same aspect yields different recommendations for demanding vs casual purposes."""
    search_evidence = {
        "aspect_distributions": {
            "RAM Size": {"8 GB": 60, "16 GB": 45, "32 GB": 20},
        }
    }

    # Demanding purpose: software engineering / video editing
    pro_result = AspectEngine.discover_and_prioritize(
        target_product="laptop",
        search_evidence=search_evidence,
        items=[],
        purpose="heavy video editing and software engineering",
        budget=800.0,
    )
    # Pro should recommend 16GB or 32GB, not the 8GB (even though 8GB has higher 60 count!)
    assert pro_result.primary_aspect.recommended_value in ("16 GB", "32 GB")
    assert pro_result.primary_aspect.recommended_value != "8 GB"

    # Casual purpose: browsing and reading
    casual_result = AspectEngine.discover_and_prioritize(
        target_product="laptop",
        search_evidence=search_evidence,
        items=[],
        purpose="everyday browsing and light reading",
        budget=300.0,
    )
    # Casual recommends balanced middle/popular
    assert casual_result.primary_aspect.recommended_value in ("8 GB", "16 GB")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
