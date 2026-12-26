"""Tests for Authority 3 & Phase 4: Dynamic Taxonomy Registry & Versioned Cache.

Verifies:
1. Authority Inversion: RegistryStore dynamically discovers and write-through caches
   aspects for arbitrary eBay categories (not limited to hardcoded seeds).
2. Write-Through Caching: Aspects are populated into SQLite on demand with 5-channel
   capabilities generated.
3. 7-Day TTL Cache Freshness: Fresh records are served directly from local database.
4. Circuit Breaker Fallback: Consecutive failure tracking, cooldown protection, and
   graceful degradation without crashing.
5. Dynamic Capability Lookups: get_capability and get_supported_capabilities_for_category
   resolve aspects for newly encountered categories on the fly.
"""

import os
import time
from unittest.mock import patch
import pytest
from backend.filters.registry_store import RegistryStore, utc_now_iso


def _has_live_ebay_creds() -> bool:
    return bool(
        (os.environ.get("EBAY_CLIENT_ID") or "").strip()
        and (os.environ.get("EBAY_CLIENT_SECRET") or "").strip()
    )


_REQUIRE_LIVE_EBAY = pytest.mark.skipif(
    not _has_live_ebay_creds(),
    reason="Live eBay Taxonomy API test requires EBAY_CLIENT_ID and EBAY_CLIENT_SECRET",
)


@_REQUIRE_LIVE_EBAY
@pytest.mark.live_ebay
def test_registry_write_through_cache_unseen_category():
    """Unseen category (38204 - Antique Furniture) dynamically writes through and caches aspects."""
    store = RegistryStore(":memory:")
    store.seed_default_matrix()

    # Category 38204 was NOT in the initial hardcoded seeds
    aspects = store.get_category_aspects("EBAY_US", "38204")
    assert len(aspects) >= 20, f"Expected >= 20 aspects discovered for Cat 38204, got {len(aspects)}"

    aspect_names = {a["aspect_name"] for a in aspects}
    assert "Item Width" in aspect_names
    assert "Material" in aspect_names or "Item Length" in aspect_names

    # Check that 5-channel capabilities were generated
    cap_browse = store.get_capability("item_width", "browse_api", "EBAY_US", category_id="38204")
    assert cap_browse is not None
    assert cap_browse["support_status"] == "supported"
    assert cap_browse["mapping"]["kind"] == "aspect_filter"

    cap_android = store.get_capability("item_width", "android", "EBAY_US", category_id="38204")
    assert cap_android is not None
    assert cap_android["support_status"] == "supported"


def test_registry_aspect_cache_freshness_ttl():
    """Cached aspects within 7-day TTL are served from local database without network calls."""
    store = RegistryStore(":memory:")
    store.seed_default_matrix()

    # First fetch populates cache
    aspects_1 = store.get_category_aspects("EBAY_US", "177")
    assert len(aspects_1) > 0

    # Second fetch returns immediately from local SQLite
    aspects_2 = store.get_category_aspects("EBAY_US", "177")
    assert len(aspects_2) == len(aspects_1)
    assert aspects_2[0]["observed_at"] == aspects_1[0]["observed_at"]


def test_registry_circuit_breaker_protection():
    """Circuit breaker trips after 3 consecutive failures and recovers on success."""
    store = RegistryStore(":memory:")
    assert store.is_circuit_breaker_open() is False

    # Simulate 3 failures
    store.record_circuit_breaker_failure()
    store.record_circuit_breaker_failure()
    store.record_circuit_breaker_failure()

    assert store.is_circuit_breaker_open() is True

    # With circuit breaker open, calls degrade gracefully to empty list without crashing
    res = store.get_category_aspects("EBAY_US", "99999999")
    assert res == []

    # Reset on success
    store.record_circuit_breaker_success()
    assert store.is_circuit_breaker_open() is False


@_REQUIRE_LIVE_EBAY
@pytest.mark.live_ebay
def test_registry_dynamic_capability_lookup():
    """get_capability triggers dynamic write-through when category is not yet loaded."""
    store = RegistryStore(":memory:")
    store.seed_default_matrix()

    # Querying capability for Cat 38204 before calling get_category_aspects directly
    cap = store.get_capability("item_width", "browse_api", "EBAY_US", category_id="38204")
    assert cap is not None
    assert cap["category_id"] == "38204"
    assert cap["support_status"] == "supported"


@_REQUIRE_LIVE_EBAY
@pytest.mark.live_ebay
def test_registry_supported_capabilities_for_category():
    """get_supported_capabilities_for_category enumerates all supported browse_api filters."""
    store = RegistryStore(":memory:")
    store.seed_default_matrix()

    caps = store.get_supported_capabilities_for_category("EBAY_US", category_id="38204")
    assert len(caps) >= 20, f"Expected >= 20 supported capabilities for Cat 38204, got {len(caps)}"
    filter_ids = {c["filter_id"] for c in caps}
    assert "item_width" in filter_ids


def test_registry_write_through_cache_unseen_category_offline_deterministic():
    """Deterministic offline verification of RegistryStore write-through caching & 5-channel capabilities."""
    mock_aspects = [
        {"localizedAspectName": "Item Width", "aspectConstraint": {"aspectDataType": "STRING", "aspectUsage": "RECOMMENDED"}},
        {"localizedAspectName": "Material", "aspectConstraint": {"aspectDataType": "STRING", "aspectUsage": "RECOMMENDED"}},
        {"localizedAspectName": "Item Length", "aspectConstraint": {"aspectDataType": "STRING", "aspectUsage": "OPTIONAL"}},
        {"localizedAspectName": "Brand", "aspectConstraint": {"aspectDataType": "STRING", "aspectUsage": "RECOMMENDED"}},
    ]
    store = RegistryStore(":memory:")
    store.seed_default_matrix()

    with patch("backend.ebay.taxonomy_client.TaxonomyClient.get_aspects_sync", return_value=mock_aspects):
        aspects = store.get_category_aspects("EBAY_US", "38204")
        assert len(aspects) == 4
        aspect_names = {a["aspect_name"] for a in aspects}
        assert {"Item Width", "Material", "Item Length", "Brand"}.issubset(aspect_names)

        cap_taxonomy = store.get_capability("item_width", "taxonomy_api", "EBAY_US", category_id="38204")
        assert cap_taxonomy is not None
        assert cap_taxonomy["support_status"] == "supported"
        assert cap_taxonomy["verification_status"] == "passed"
        assert cap_taxonomy["mapping"]["kind"] == "taxonomy_metadata"

        # Discovering an aspect in Taxonomy API does NOT fabricate Browse API or UI verification
        cap_browse = store.get_capability("item_width", "browse_api", "EBAY_US", category_id="38204")
        assert cap_browse is not None
        assert cap_browse["support_status"] == "unknown"
        assert cap_browse["verification_status"] == "unverified"

        cap_android = store.get_capability("item_width", "android", "EBAY_US", category_id="38204")
        assert cap_android is not None
        assert cap_android["support_status"] == "unknown"
        assert cap_android["verification_status"] == "unverified"

        caps = store.get_supported_capabilities_for_category("EBAY_US", category_id="38204", channel_id="taxonomy_api")
        assert "item_width" in {c["filter_id"] for c in caps}
