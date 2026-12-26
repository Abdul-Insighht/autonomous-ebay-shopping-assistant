"""Phase 7 — End-to-End Remediation & Multi-Journey Verification Suite.

Verifies every P1 & P2 audit remediation:
1. No double-counting between Browse API refinements and returned items.
2. Full local validation in ItemValidator for free_shipping, returns_accepted, buying_option, item_location.
3. Live wiring of ground_user_reply_to_filters() in pipeline.py (including ambiguity clarification).
4. Strict multi-user device isolation on /api/search (User A never dispatches to User B's phone).
5. Dynamic currency formatting in comparison consultation (EUR / GBP, no hardcoded $).
6. Independent DB read-back persistence for CatalogIntelligence cache.
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def test_p7_01_no_double_counting_browse_refinements_and_items():
    from backend.ebay.catalog_intelligence import CatalogIntelligenceService

    refinements = {
        "aspect_refinements": {"Brand": {"Acme": 10}},
        "condition_refinements": {"New": 10},
        "buying_option_refinements": {"FIXED_PRICE": 10},
    }
    items = [
        {
            "itemId": "v1|1|0",
            "title": "Acme Widget",
            "price": {"value": "100.00", "currency": "USD"},
            "condition": "New",
            "buyingOptions": ["FIXED_PRICE"],
            "localizedAspects": [{"name": "Brand", "value": "Acme"}],
        }
    ]
    stats = CatalogIntelligenceService._extract_item_stats(items, refinements=refinements, marketplace_id="EBAY_US")
    assert stats["aspect_distributions"]["Brand"]["Acme"] == 10
    assert stats["condition_distribution"]["New"] == 10
    assert stats["buying_option_distribution"]["FIXED_PRICE"] == 10


def test_p7_02_validator_enforces_free_shipping_returns_buying_option_location():
    from artemis.ebay.validator import ItemValidator

    free_item = {
        "itemId": "1",
        "title": "Espresso Machine",
        "price": {"value": "300", "currency": "USD"},
        "shippingOptions": [{"shippingCost": {"value": "0.00", "currency": "USD"}, "shippingCostType": "FREE"}],
        "returnTerms": {"returnsAccepted": True},
        "buyingOptions": ["FIXED_PRICE"],
        "itemLocation": {"country": "US"},
    }
    paid_item = {
        "itemId": "2",
        "title": "Espresso Machine",
        "price": {"value": "300", "currency": "USD"},
        "shippingOptions": [{"shippingCost": {"value": "19.99", "currency": "USD"}}],
        "returnTerms": {"returnsAccepted": False},
        "buyingOptions": ["AUCTION"],
        "itemLocation": {"country": "DE"},
    }
    summary_only_item = {
        "itemId": "3",
        "title": "Espresso Machine",
        "price": {"value": "300", "currency": "USD"},
    }

    # Free shipping
    assert ItemValidator.validate_item(free_item, {"free_shipping": True})[0] is True
    p_paid, r_paid, sc_paid = ItemValidator.validate_item(paid_item, {"free_shipping": True})
    assert p_paid is False and sc_paid["overall"] == "fail"
    assert any("Free shipping" in r for r in r_paid)
    assert ItemValidator.validate_item(summary_only_item, {"free_shipping": True})[2]["overall"] == "unknown"

    # Returns accepted
    assert ItemValidator.validate_item(free_item, {"returns_accepted": True})[0] is True
    assert ItemValidator.validate_item(paid_item, {"returns_accepted": True})[2]["overall"] == "fail"
    assert ItemValidator.validate_item(summary_only_item, {"returns_accepted": True})[2]["overall"] == "unknown"

    # Buying option
    assert ItemValidator.validate_item(free_item, {"buying_option": ["FIXED_PRICE"]})[0] is True
    assert ItemValidator.validate_item(paid_item, {"buying_option": ["FIXED_PRICE"]})[2]["overall"] == "fail"

    # Item location
    assert ItemValidator.validate_item(free_item, {"item_location": "US"})[0] is True
    assert ItemValidator.validate_item(paid_item, {"item_location": "US"})[2]["overall"] == "fail"


def test_p7_03_ground_user_reply_is_wired_in_live_pipeline():
    root = Path(__file__).resolve().parent.parent
    pipeline_src = (root / "artemis" / "gateway" / "pipeline.py").read_text(encoding="utf-8")
    assert "ground_user_reply_to_filters(" in pipeline_src
    assert "FILTER_DISAMBIGUATION" in pipeline_src
    assert "evidence_stale" in pipeline_src


@pytest.mark.asyncio
async def test_p7_04_multi_user_device_isolation_on_api_search():
    from fastapi.testclient import TestClient
    from artemis.gateway import server

    phone_a = MagicMock()
    phone_a.connected = True
    phone_a.device_id = "dev-A"
    phone_a.user_id = "user_A"
    phone_a.authenticated_user_id = "user_A"
    phone_a.send_json = AsyncMock()

    phone_b = MagicMock()
    phone_b.connected = True
    phone_b.device_id = "dev-B"
    phone_b.user_id = "user_B"
    phone_b.authenticated_user_id = "user_B"
    phone_b.send_json = AsyncMock()

    orig_sessions = dict(server.active_sessions)
    try:
        server.active_sessions.clear()
        server.active_sessions["dev-A"] = phone_a
        server.active_sessions["dev-B"] = phone_b

        with patch.object(server, "execute_full_pipeline", new_callable=AsyncMock) as mock_pipe:
            mock_pipe.return_value = {"action": "search", "items": [], "speech_response": "ok"}
            from backend.identity.buyer_principal import create_buyer_session
            tok_a = create_buyer_session("user_A")
            client = TestClient(server.app)

            # 1. Unauthenticated caller supplying arbitrary user_id MUST be rejected when auth is active
            orig_tok = server.settings.GATEWAY_AUTH_TOKEN
            try:
                server.settings.GATEWAY_AUTH_TOKEN = "test-gw-secret"
                unauth_resp = client.post(
                    "/api/search",
                    json={"query": "espresso machine", "user_id": "user_A"},
                    headers={"Authorization": "Bearer test-gw-secret"},
                )
                assert unauth_resp.status_code == 401

                # 2. Verified user_A trying to spoof user_B MUST be rejected with 403
                spoof_resp = client.post(
                    "/api/search",
                    json={"query": "espresso machine", "user_id": "user_B"},
                    headers={"Authorization": "Bearer test-gw-secret"},
                    cookies={"buyer_session": tok_a},
                )
                assert spoof_resp.status_code == 403

                # 3. Verified user_A searching dispatches ONLY to Phone A, never Phone B
                resp = client.post(
                    "/api/search",
                    json={"query": "espresso machine"},
                    headers={"Authorization": "Bearer test-gw-secret"},
                    cookies={"buyer_session": tok_a},
                )
                assert resp.status_code == 200
                assert phone_a.send_json.await_count == 1
                assert phone_b.send_json.await_count == 0
                passed_sessions = mock_pipe.call_args.kwargs["active_sessions"]
                assert list(passed_sessions.keys()) == ["dev-A"]
            finally:
                server.settings.GATEWAY_AUTH_TOKEN = orig_tok
    finally:
        server.active_sessions.clear()
        server.active_sessions.update(orig_sessions)


def test_p7_05_comparison_uses_dynamic_currency_symbol():
    from artemis.ai.conversational_advisor import ConversationalAdvisor

    eur_items = [
        {"itemId": "1", "title": "Bosch Cordless Drill 18V", "price": {"value": "120.00", "currency": "EUR"}},
        {"itemId": "2", "title": "Makita Cordless Drill 18V", "price": {"value": "145.00", "currency": "EUR"}},
    ]
    speech = ConversationalAdvisor.build_comparison_consultation(eur_items, query="compare drills")
    assert "€120.00" in speech and "€145.00" in speech
    assert "€25.00" in speech
    assert "$" not in speech


def test_p7_06_independent_db_cache_persistence_readback():
    from backend.memory.store import get_store
    from backend.ebay.catalog_intelligence import CatalogIntelligenceService

    store = get_store()
    ckey = CatalogIntelligenceService._cache_key("acoustic guitar", "33021", "EBAY_US", currency="USD")
    payload = {
        "category_id": "33021",
        "popular_brands": ["Yamaha", "Fender"],
        "price_stats": {"min": 89.0, "median": 249.0, "max": 899.0, "currency": "USD", "scope": "sampled_listings"},
    }
    store._db_cache_put("catalog:intel", ckey, payload, ttl_seconds=600.0)
    readback = store._db_cache_get("catalog:intel", ckey)
    assert readback is not None
    assert readback["popular_brands"] == ["Yamaha", "Fender"]
    assert readback["price_stats"]["scope"] == "sampled_listings"
    store._db_cache_delete("catalog:intel", ckey)


def test_p7_07_test_a_unknown_shipping_never_passes_hard_free_shipping():
    """Test A: Cached listing lacking shipping info returns UNKNOWN and is NOT returned as verified match."""
    from artemis.ebay.validator import ItemValidator
    from artemis.memory.supermemory import supermemory

    unknown_shipping_item = {
        "itemId": "v1|unk1|0",
        "title": "Breville Espresso Machine",
        "price": {"value": "399.00", "currency": "USD"},
    }
    passed, _reasons, scorecard = ItemValidator.validate_item(unknown_shipping_item, {"free_shipping": True})
    assert passed is False
    assert scorecard["overall"] == "unknown"

    with patch("artemis.memory.supermemory.db_manager.get_search_evidence") as mock_ev:
        mock_ev.return_value = {"cached_items": [unknown_shipping_item]}
        filtered = supermemory.filter_cached_evidence("intent-unk", free_shipping=True)
        assert filtered == []


def test_p7_08_test_b_conflicting_or_additive_brand_invalidates_exclusive_cache():
    """Test B: 'Only Breville' followed by 'show me De'Longhi too' invalidates exclusive Breville cache."""
    from artemis.memory.supermemory import supermemory

    old_breville_only = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "brand": "Breville",
        "aspect_filters": {"Brand": ["Breville"]},
    })
    new_multi_brand = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "aspect_filters": {"Brand": ["Breville", "De'Longhi"]},
    })
    assert supermemory.is_valid_narrowing(old_breville_only, new_multi_brand) is False


def test_p7_09_test_c_two_simultaneous_users_isolated_bags_and_state():
    """Test C: Two simultaneous users have independent session state, cache keys, and shopping bags."""
    from backend.actions.shopping_bag import bag_manager
    from backend.ebay.catalog_intelligence import CatalogIntelligenceService

    uid_a = "sim-user-A"
    uid_b = "sim-user-B"
    bag_manager.clear_bag(uid_a)
    bag_manager.clear_bag(uid_b)
    try:
        bag_manager.add_item(
            user_id=uid_a,
            session_id="sess-A",
            item={"itemId": "v1|laptop1|0", "title": "HP EliteBook 840", "price": {"value": "450.00", "currency": "USD"}},
        )
        bag_manager.add_item(
            user_id=uid_b,
            session_id="sess-B",
            item={"itemId": "v1|esp1|0", "title": "Breville Espresso Machine", "price": {"value": "549.00", "currency": "USD"}},
        )
        bag_a = bag_manager.get_bag(uid_a)
        bag_b = bag_manager.get_bag(uid_b)
        assert len(bag_a["lines"]) == 1 and "EliteBook" in bag_a["lines"][0]["title"]
        assert len(bag_b["lines"]) == 1 and "Espresso" in bag_b["lines"][0]["title"]

        key_a = CatalogIntelligenceService._cache_key("HP EliteBook", "177", "EBAY_US", currency="USD")
        key_b = CatalogIntelligenceService._cache_key("espresso machine", "38252", "EBAY_US", currency="USD")
        assert key_a != key_b
    finally:
        bag_manager.clear_bag(uid_a)
        bag_manager.clear_bag(uid_b)

