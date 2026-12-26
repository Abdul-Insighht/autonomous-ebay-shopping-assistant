"""Phase 4 Marketplace Intelligence — Freshness Fingerprint & Deduplication Tests."""

import time
import pytest

from backend.ebay.evidence_freshness import EvidenceFreshnessPolicy


def test_fingerprint_deterministic_and_invalidates_on_constraint_change():
    fp1 = EvidenceFreshnessPolicy.compute_fingerprint(
        "  Coffee   Grinder ",
        category_id="20673",
        constraints={"price_max": 120, "aspect_filters": {"Type": ["Burr", "Conical"]}},
    )
    fp2 = EvidenceFreshnessPolicy.compute_fingerprint(
        "coffee grinder",
        category_id="20673",
        constraints={"price_max": 120, "aspect_filters": {"type": ["conical", "burr"]}},
    )
    assert fp1 == fp2

    # Budget change must invalidate fingerprint
    fp_budget = EvidenceFreshnessPolicy.compute_fingerprint(
        "coffee grinder",
        category_id="20673",
        constraints={"price_max": 80, "aspect_filters": {"Type": ["Burr", "Conical"]}},
    )
    assert fp_budget != fp1

    # Adding a new aspect filter must invalidate fingerprint
    fp_aspect = EvidenceFreshnessPolicy.compute_fingerprint(
        "coffee grinder",
        category_id="20673",
        constraints={
            "price_max": 120,
            "aspect_filters": {"Type": ["Burr", "Conical"], "Material": ["Stainless Steel"]},
        },
    )
    assert fp_aspect != fp1


def test_evidence_freshness_ttl_and_fingerprint_check():
    now = time.time()
    fp = EvidenceFreshnessPolicy.compute_fingerprint("Hydraulic Floor Jack", "179416", {"price_max": 200})
    evidence = {
        "items": [{"itemId": "v1|1|0", "title": "3-Ton Hydraulic Floor Jack"}],
        "fingerprint": fp,
        "fetched_at": now - 60,
    }
    assert EvidenceFreshnessPolicy.is_evidence_fresh(evidence, fp, max_age_seconds=900, now=now) is True
    # Stale beyond TTL
    assert EvidenceFreshnessPolicy.is_evidence_fresh(evidence, fp, max_age_seconds=30, now=now) is False
    # Wrong fingerprint (constraint changed)
    assert EvidenceFreshnessPolicy.is_evidence_fresh(evidence, "different_fp_hash", max_age_seconds=900, now=now) is False


def test_hydrate_evidence_from_catalog_intel_for_unseen_category():
    now = time.time()
    orig_ts = now - 120.0
    active_state = {
        "current_task_id": "task-tent-1",
        "category_id": "180015",
        "catalog_intelligence": {
            "source_task_id": "task-tent-1",
            "category_id": "180015",
            "fetched_at": orig_ts,
            "aspect_distributions": {
                "Capacity": {"2 Person": 1400, "4 Person": 980},
                "Season": {"3 Season": 1200, "4 Season": 450},
            },
            "sample_items": [{"itemId": "v1|99|0", "title": "Ultralight 2 Person Tent"}],
            "popular_brands": ["REI", "MSR"],
            "price_stats": {"min": 45, "median": 120, "max": 350},
        },
    }
    promoted = EvidenceFreshnessPolicy.hydrate_evidence_from_catalog_intel(active_state, "Camping Tent", now=now)
    assert promoted is not None
    assert promoted["source"] == "catalog_intelligence_promoted"
    assert promoted["evidence_scope"] == "task_owned"
    # Original timestamp MUST be preserved (never reset to now!)
    assert promoted["fetched_at"] == orig_ts
    assert promoted["source_fetched_at"] == orig_ts
    expected_fp = EvidenceFreshnessPolicy.compute_fingerprint("Camping Tent", "180015", active_state)
    assert promoted["fingerprint"] == expected_fp
    assert EvidenceFreshnessPolicy.is_evidence_fresh(
        promoted, expected_fp, expected_task_id="task-tent-1", require_task_owned=True, now=now
    ) is True


def test_catalog_intel_provenance_prevents_stale_promotion_and_cross_task_stamping():
    now = time.time()
    # 1. Undated or stale shared catalog_intelligence must NOT be promoted
    stale_state = {
        "current_task_id": "task-B",
        "category_id": "31519",
        "catalog_intelligence": {
            "source_task_id": "task-A",
            "fetched_at": now - 3600.0,  # stale (1 hour old > 15m TTL)
            "sample_items": [{"itemId": "v1|old|0", "title": "Old Bag"}],
        },
    }
    assert EvidenceFreshnessPolicy.hydrate_evidence_from_catalog_intel(stale_state, "Laptop Bag", now=now) is None

    # 2. Fresh shared catalog_intelligence from Task A preserves source_task_id & shared_catalog scope
    shared_state = {
        "current_task_id": "task-B",
        "category_id": "31519",
        "catalog_intelligence": {
            "source_task_id": "task-A",
            "fetched_at": now - 60.0,
            "sample_items": [{"itemId": "v1|shared|0", "title": "Shared Bag"}],
        },
    }
    promoted = EvidenceFreshnessPolicy.hydrate_evidence_from_catalog_intel(shared_state, "Laptop Bag", now=now)
    assert promoted is not None
    assert promoted["evidence_scope"] == "shared_catalog"
    assert promoted["source_task_id"] == "task-A"
    assert promoted["task_id"] is None
    assert promoted["source_fetched_at"] == now - 60.0
    # Must NOT pass require_task_owned=True at Stage 4
    assert EvidenceFreshnessPolicy.is_evidence_fresh(
        promoted, promoted["fingerprint"], expected_task_id="task-B", require_task_owned=True, now=now
    ) is False


@pytest.mark.asyncio
async def test_targeted_get_item_hydration_and_refresh_skips_browse_search():
    from unittest.mock import AsyncMock

    class FakeEbayClient:
        def __init__(self):
            self.search = AsyncMock(side_effect=AssertionError("Browse search must NOT be called"))
            self.called_ids = []
            self.refresh_flags = []

        async def get_item(self, item_id, *, context=None, refresh=False):
            self.called_ids.append(item_id)
            self.refresh_flags.append(refresh)
            return {
                "itemId": item_id,
                "title": f"Hydrated {item_id}",
                "price": {"value": "24.99", "currency": "USD"},
                "localizedAspects": [{"name": "Material", "value": "Nylon"}],
            }

    cached = [
        {"itemId": "v1|101|0", "title": "Bag 1"},
        {"itemId": "v1|102|0", "title": "Bag 2"},
    ]

    # PARTIALLY_SUFFICIENT -> targeted hydration (refresh=False), 0 Browse calls
    client_partial = FakeEbayClient()
    res_partial = await EvidenceFreshnessPolicy.targeted_hydrate_items(cached, client_partial, refresh=False)
    assert res_partial is not None
    assert res_partial["source"] == "targeted_get_item_hydration"
    assert res_partial["hydrated_ids"] == ["v1|101|0", "v1|102|0"]
    assert client_partial.refresh_flags == [False, False]
    assert client_partial.search.call_count == 0

    # STALE -> targeted refresh (refresh=True), 0 Browse calls
    client_stale = FakeEbayClient()
    res_stale = await EvidenceFreshnessPolicy.targeted_hydrate_items(cached, client_stale, refresh=True)
    assert res_stale is not None
    assert res_stale["source"] == "targeted_get_item_refresh"
    assert client_stale.called_ids == ["v1|101|0", "v1|102|0"]
    assert client_stale.refresh_flags == [True, True]
    assert client_stale.search.call_count == 0


def test_catalog_intelligence_dataclass_never_fabricates_fetched_at():
    from backend.ebay.catalog_intelligence import CatalogIntelligence

    intel = CatalogIntelligence(query="Laptop Bag", category_id="31519")
    assert intel.fetched_at is None
    assert intel.evidence_scope == "shared_catalog"
    ev = intel.to_search_evidence_dict()
    assert ev["evidence_scope"] == "shared_catalog"
    assert ev["source_fetched_at"] is None
    assert ev["fetched_at"] is None
    assert ev["timestamp"] is None
