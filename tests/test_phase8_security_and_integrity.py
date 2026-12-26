"""Phase 8 — Security Containment, Evidence Integrity & Cache Isolation Regression Suite."""
from __future__ import annotations

import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Priority 1 — Authentication & Tenant Isolation
# ---------------------------------------------------------------------------

def test_p8_01_search_requires_buyer_and_supports_bearer_token_without_cross_device_dispatch():
    from fastapi.testclient import TestClient
    from artemis.gateway import server
    from backend.identity.buyer_principal import create_buyer_session

    phone_a = MagicMock(connected=True, device_id="dev-A", user_id="user_A", authenticated_user_id="user_A", send_json=AsyncMock())
    phone_b = MagicMock(connected=True, device_id="dev-B", user_id="user_B", authenticated_user_id="user_B", send_json=AsyncMock())

    orig_sessions = dict(server.active_sessions)
    orig_gw = server.settings.GATEWAY_AUTH_TOKEN
    try:
        server.active_sessions.clear()
        server.active_sessions["dev-A"] = phone_a
        server.active_sessions["dev-B"] = phone_b
        server.settings.GATEWAY_AUTH_TOKEN = "shared-gateway-secret-token"

        client = TestClient(server.app)
        with patch.object(server, "execute_full_pipeline", new_callable=AsyncMock) as mock_pipe:
            mock_pipe.return_value = {"action": "search", "items": [], "speech_response": "ok"}

            # 1. Completely unauthenticated -> 401
            r_unauth = client.post("/api/search", json={"query": "espresso machine"})
            assert r_unauth.status_code == 401

            # 2. Gateway token alone without buyer identity -> 401 (no dispatch to Phone A or Phone B!)
            r_gw_only = client.post(
                "/api/search",
                json={"query": "espresso machine"},
                headers={"Authorization": "Bearer shared-gateway-secret-token"},
            )
            assert r_gw_only.status_code == 401
            assert phone_a.send_json.await_count == 0
            assert phone_b.send_json.await_count == 0

            # 3. Valid User A Bearer token -> 200 and dispatches ONLY to Phone A
            tok_a = create_buyer_session("user_A", session_id="sess-A")
            r_bearer = client.post(
                "/api/search",
                json={"query": "espresso machine"},
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            assert r_bearer.status_code == 200
            assert phone_a.send_json.await_count == 1
            assert phone_b.send_json.await_count == 0
            assert list(mock_pipe.call_args.kwargs["active_sessions"].keys()) == ["dev-A"]

            # 4. User A attempting to spoof User B -> 403
            r_spoof = client.post(
                "/api/search",
                json={"query": "espresso machine", "user_id": "user_B"},
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            assert r_spoof.status_code == 403
    finally:
        server.active_sessions.clear()
        server.active_sessions.update(orig_sessions)
        server.settings.GATEWAY_AUTH_TOKEN = orig_gw


def test_p8_02_websocket_rejects_gateway_token_impersonation():
    from artemis.gateway import server

    orig_gw = server.settings.GATEWAY_AUTH_TOKEN
    try:
        server.settings.GATEWAY_AUTH_TOKEN = "shared-gateway-secret-token"
        ws = MagicMock()
        ws.headers = {
            "authorization": "Bearer shared-gateway-secret-token",
            "x-user-id": "victim_user",
        }
        ws.query_params = {}
        ws.cookies = {}
        assert server._verify_ws_credential(ws) is None

        # Query string gateway token must also be rejected
        ws2 = MagicMock()
        ws2.headers = {}
        ws2.query_params = {"token": "shared-gateway-secret-token"}
        ws2.cookies = {}
        assert server._verify_ws_credential(ws2) is None
    finally:
        server.settings.GATEWAY_AUTH_TOKEN = orig_gw


def test_p8_03_dashboard_does_not_auto_mint_generic_buyer_session():
    from fastapi.testclient import TestClient
    from artemis.gateway import server

    client = TestClient(server.app)
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert "buyer_session" not in resp.cookies


def test_p8_04_active_candidates_blocks_cross_user_session_access():
    from fastapi.testclient import TestClient
    from artemis.gateway import server
    from artemis.gateway.pipeline import _session_active_states
    from backend.identity.buyer_principal import create_buyer_session

    _session_active_states["sess-victim"] = {"user_id": "user_victim", "items": [{"itemId": "secret1"}]}
    try:
        tok_attacker = create_buyer_session("user_attacker", session_id="sess-attacker")
        client = TestClient(server.app)
        resp = client.get(
            "/api/active_candidates?session_id=sess-victim",
            headers={"Authorization": f"Bearer {tok_attacker}"},
        )
        assert resp.status_code == 403
    finally:
        _session_active_states.pop("sess-victim", None)


@pytest.mark.asyncio
async def test_p8_05_broadcast_fails_closed_without_owner():
    from artemis.gateway import pipeline
    from backend.identity.buyer_principal import BuyerPrincipal

    ws_a = MagicMock(send_text=AsyncMock())
    ws_b = MagicMock(send_text=AsyncMock())
    pipeline.registered_dashboards[ws_a] = BuyerPrincipal("user_A", "sess-A", None, 9999999999)
    pipeline.registered_dashboards[ws_b] = BuyerPrincipal("user_B", "sess-B", None, 9999999999)
    try:
        # Unscoped broadcast MUST NOT deliver to anyone
        await pipeline.broadcast_to_dashboards({"type": "search_result", "data": {"items": []}})
        assert ws_a.send_text.await_count == 0
        assert ws_b.send_text.await_count == 0

        # Owner-scoped broadcast delivers ONLY to user_A
        await pipeline.broadcast_to_dashboards({"type": "search_result", "data": {"items": []}}, owner_user_id="user_A")
        assert ws_a.send_text.await_count == 1
        assert ws_b.send_text.await_count == 0
    finally:
        pipeline.registered_dashboards.pop(ws_a, None)
        pipeline.registered_dashboards.pop(ws_b, None)


def test_p8_06_production_requires_persistent_signing_key():
    from backend.identity import buyer_principal

    with patch.dict(os.environ, {"ARTEMIS_ENV": "production", "BUYER_SESSION_SIGNING_KEY": "", "GATEWAY_AUTH_TOKEN": "short"}, clear=False):
        with pytest.raises(RuntimeError, match="BUYER_SESSION_SIGNING_KEY"):
            buyer_principal._secret()


# ---------------------------------------------------------------------------
# Priority 3 — Evidence Correctness (Validator)
# ---------------------------------------------------------------------------

def test_p8_07_missing_price_is_unknown_never_pass():
    from artemis.ebay.validator import ItemValidator

    item = {"itemId": "x", "title": "HP EliteBook 840"}
    passed, _reasons, scorecard = ItemValidator.validate_item(item, {"price_max": 500})
    assert passed is False
    assert scorecard["overall"] == "unknown"


def test_p8_08_country_name_normalization_blocks_mismatch():
    from artemis.ebay.validator import ItemValidator

    item = {"itemId": "x", "title": "Bosch Drill", "price": {"value": "100"}, "itemLocation": {"country": "DE"}}
    passed, _reasons, scorecard = ItemValidator.validate_item(item, {"item_location": "United States"})
    assert passed is False
    assert scorecard["overall"] == "fail"

    passed_match, _, sc_match = ItemValidator.validate_item(item, {"item_location": "Germany"})
    assert passed_match is True and sc_match["overall"] == "pass"


def test_p8_09_strict_dimensional_matching_rejects_inexact_specs():
    from artemis.ebay.validator import ItemValidator

    assert ItemValidator.validate_attribute("16 inch", "15 inch", "Screen Size") == "FAIL"
    assert ItemValidator.validate_attribute("500 GB", "512 GB", "SSD Capacity") == "FAIL"
    assert ItemValidator.validate_attribute("107 kg", "100 kg", "Weight") == "FAIL"
    # True physical equivalences still PASS
    assert ItemValidator.validate_attribute("1024 GB", "1 TB", "SSD Capacity") == "PASS"
    assert ItemValidator.validate_attribute("5000 g", "5 kg", "Weight") == "PASS"


# ---------------------------------------------------------------------------
# Priority 4 — Full Retrieval-Context Cache Key Integrity
# ---------------------------------------------------------------------------

def test_p8_10_supermemory_cache_key_isolates_marketplace_currency_locale_returns():
    from artemis.memory.supermemory import supermemory

    base = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "marketplace": "EBAY_US",
        "currency": "USD",
        "locale": "en-US",
        "returns_accepted": True,
    })
    diff_mkt = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "marketplace": "EBAY_DE",
        "currency": "EUR",
        "locale": "de-DE",
        "returns_accepted": True,
    })
    removed_returns = supermemory.build_cache_key({
        "search_query": "espresso machine",
        "marketplace": "EBAY_US",
        "currency": "USD",
        "locale": "en-US",
        "returns_accepted": False,
    })
    assert base != diff_mkt
    assert base != removed_returns
    assert supermemory.is_valid_narrowing(base, diff_mkt) is False
    assert supermemory.is_valid_narrowing(base, removed_returns) is False


# ---------------------------------------------------------------------------
# True Concurrent Multi-User Async Isolation Test
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_p8_11_true_concurrent_two_user_requests_isolated():
    from artemis.gateway.pipeline import get_turn_lock, _session_active_states

    async def simulate_user(uid: str, sid: str, product: str):
        async with get_turn_lock(sid):
            _session_active_states[sid] = {"user_id": uid, "search_query": product}
            await asyncio.sleep(0.02)
            return dict(_session_active_states[sid])

    res_a, res_b = await asyncio.gather(
        simulate_user("user_A", "conc-sess-A", "HP EliteBook"),
        simulate_user("user_B", "conc-sess-B", "espresso machine"),
    )
    try:
        assert res_a == {"user_id": "user_A", "search_query": "HP EliteBook"}
        assert res_b == {"user_id": "user_B", "search_query": "espresso machine"}
    finally:
        _session_active_states.pop("conc-sess-A", None)
        _session_active_states.pop("conc-sess-B", None)


# ---------------------------------------------------------------------------
# Phase 8.1 — Device Observation, Independent Signing Key, Ownership & Prices
# ---------------------------------------------------------------------------

def test_p81_01_unauthenticated_device_observability_and_image_search_return_401():
    from fastapi.testclient import TestClient
    from artemis.gateway import server

    client = TestClient(server.app)
    endpoints = [
        ("POST", "/api/device/request_screen", None),
        ("POST", "/api/device/observe", None),
        ("GET", "/api/device/elements", None),
        ("GET", "/api/device/filter_graph", None),
        ("GET", "/api/observability/traces", None),
        ("GET", "/api/observability/metrics", None),
        ("POST", "/api/search_by_image", {"image": "dGVzdA=="}),
    ]
    for method, path, body in endpoints:
        if method == "POST":
            r = client.post(path, json=body) if body is not None else client.post(path)
        else:
            r = client.get(path)
        assert r.status_code == 401, f"Expected 401 for unauthenticated {method} {path}, got {r.status_code}"


def test_p81_02_two_user_device_observation_isolation():
    from fastapi.testclient import TestClient
    from artemis.gateway import server
    from backend.identity.buyer_principal import create_buyer_session

    phone_a = MagicMock(
        connected=True, device_id="dev-A", user_id="user_A", authenticated_user_id="user_A",
        model="Pixel-A", screen_revision=1, latest_elements=[{"text": "UserA Secret"}],
        request_screen=AsyncMock(), get_fresh_elements=AsyncMock(return_value=[{"text": "UserA Fresh"}]),
    )
    phone_a.ensure_native_menu_graph.return_value.export.return_value = {"owner": "user_A"}

    phone_b = MagicMock(
        connected=True, device_id="dev-B", user_id="user_B", authenticated_user_id="user_B",
        model="Pixel-B", screen_revision=2, latest_elements=[{"text": "UserB Secret"}],
        request_screen=AsyncMock(), get_fresh_elements=AsyncMock(return_value=[{"text": "UserB Fresh"}]),
    )
    phone_b.ensure_native_menu_graph.return_value.export.return_value = {"owner": "user_B"}

    orig_sessions = dict(server.active_sessions)
    try:
        server.active_sessions.clear()
        server.active_sessions["dev-A"] = phone_a
        server.active_sessions["dev-B"] = phone_b

        tok_a = create_buyer_session("user_A", session_id="sess-A")
        tok_c = create_buyer_session("user_C_no_phone", session_id="sess-C")
        client = TestClient(server.app)

        # User A requesting screen only hits Phone A, never Phone B
        r_req = client.post("/api/device/request_screen", headers={"Authorization": f"Bearer {tok_a}"})
        assert r_req.status_code == 200 and r_req.json()["devices"] == 1
        assert phone_a.request_screen.await_count == 1
        assert phone_b.request_screen.await_count == 0

        # User A elements returns only Phone A
        r_el = client.get("/api/device/elements", headers={"Authorization": f"Bearer {tok_a}"})
        assert r_el.status_code == 200 and r_el.json()["device"] == "Pixel-A"

        # User A observe hits only Phone A
        r_obs = client.post("/api/device/observe", headers={"Authorization": f"Bearer {tok_a}"})
        assert r_obs.status_code == 200 and r_obs.json()["device"] == "Pixel-A"
        assert phone_b.get_fresh_elements.await_count == 0

        # User C (no phone) cannot observe User A or User B's phone
        assert client.post("/api/device/request_screen", headers={"Authorization": f"Bearer {tok_c}"}).status_code == 404
        assert client.post("/api/device/observe", headers={"Authorization": f"Bearer {tok_c}"}).status_code == 404
        assert client.get("/api/device/filter_graph", headers={"Authorization": f"Bearer {tok_c}"}).status_code == 404
        assert client.get("/api/device/elements", headers={"Authorization": f"Bearer {tok_c}"}).json()["elements"] == []
    finally:
        server.active_sessions.clear()
        server.active_sessions.update(orig_sessions)


def test_p81_03_production_signing_key_never_derives_from_gateway_token():
    from backend.identity import buyer_principal

    # Production + missing buyer signing key + LONG (>=32 byte) gateway token -> MUST FAIL
    with patch.dict(
        os.environ,
        {
            "ARTEMIS_ENV": "production",
            "BUYER_SESSION_SIGNING_KEY": "",
            "GATEWAY_AUTH_TOKEN": "A" * 64,
        },
        clear=False,
    ):
        with pytest.raises(RuntimeError, match="BUYER_SESSION_SIGNING_KEY"):
            buyer_principal._secret()

    # Production + valid 32+ byte BUYER_SESSION_SIGNING_KEY -> succeeds
    with patch.dict(
        os.environ,
        {
            "ARTEMIS_ENV": "production",
            "BUYER_SESSION_SIGNING_KEY": "S" * 40,
            "GATEWAY_AUTH_TOKEN": "A" * 64,
        },
        clear=False,
    ):
        assert buyer_principal._secret() == b"S" * 40

    # Development fallback -> succeeds
    with patch.dict(
        os.environ,
        {
            "ARTEMIS_ENV": "development",
            "REQUIRE_PERSISTENT_SIGNING_KEY": "0",
            "BUYER_SESSION_SIGNING_KEY": "",
        },
        clear=False,
    ):
        assert len(buyer_principal._secret()) >= 32


def test_p81_04_search_rejects_unknown_session_and_foreign_conversation():
    from fastapi.testclient import TestClient
    from artemis.gateway import server
    from backend.identity.buyer_principal import create_buyer_session
    from backend.memory.store import get_store

    store = get_store()
    victim_user = store.get_or_create_user("user_victim_conv")
    victim_conv = store.create_conversation(victim_user["id"])
    tok_a = create_buyer_session("user_A", session_id="sess-A-own")
    client = TestClient(server.app)

    # Unknown session_id (not owned by user_A) -> 403
    r_unk = client.post(
        "/api/search",
        json={"query": "espresso machine", "session_id": "unknown-foreign-sess"},
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    assert r_unk.status_code == 403

    # Foreign conversation_id owned by another user -> 403
    r_conv = client.post(
        "/api/search",
        json={"query": "espresso machine", "conversation_id": victim_conv["id"]},
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    assert r_conv.status_code == 403

    # Nonexistent conversation_id -> 403 (fail-closed)
    r_nonexistent = client.post(
        "/api/search",
        json={"query": "espresso machine", "conversation_id": "conv_does_not_exist_999"},
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    assert r_nonexistent.status_code == 403


def test_p81_05_malformed_price_objects_are_unknown_never_zero_pass():
    from artemis.ebay.validator import ItemValidator

    malformed_cases = [
        {"itemId": "1", "title": "HP EliteBook 840", "price": {}},
        {"itemId": "2", "title": "HP EliteBook 840", "price": {"currency": "USD"}},
        {"itemId": "3", "title": "HP EliteBook 840", "price": {"value": ""}},
        {"itemId": "4", "title": "HP EliteBook 840", "price": {"value": "not-a-number"}},
        {"itemId": "5", "title": "HP EliteBook 840", "price": {"value": float("nan")}},
        {"itemId": "6", "title": "HP EliteBook 840", "price": {"value": float("inf")}},
        {"itemId": "7", "title": "HP EliteBook 840", "price": {"value": -50}},
    ]
    for item in malformed_cases:
        passed, _reasons, scorecard = ItemValidator.validate_item(item, {"price_max": 500})
        assert passed is False, f"Malformed price should not pass: {item}"
        assert scorecard["overall"] == "unknown", f"Expected UNKNOWN for {item}, got {scorecard['overall']}"

    # Explicit valid numeric price still passes cleanly
    valid_item = {"itemId": "8", "title": "HP EliteBook 840", "price": {"value": "299.99", "currency": "USD"}}
    assert ItemValidator.validate_item(valid_item, {"price_max": 500})[0] is True


# ---------------------------------------------------------------------------
# Phase 8.2 — Final Audit Corrections Regression Tests
# ---------------------------------------------------------------------------

def test_p82_01_conversation_ownership_all_four_cases():
    """Verify valid own conv, foreign conv, nonexistent conv, and ownerless conv handling."""
    from fastapi.testclient import TestClient
    from artemis.gateway import server
    from backend.identity.buyer_principal import create_buyer_session
    from backend.memory.store import get_store

    store = get_store()
    user_a = store.get_or_create_user("buyer_p82_A")
    user_b = store.get_or_create_user("buyer_p82_B")
    conv_a = store.create_conversation(user_a["id"])
    conv_b = store.create_conversation(user_b["id"])

    tok_a = create_buyer_session("buyer_p82_A", session_id="sess-p82-A")
    client = TestClient(server.app)

    async def fake_pipeline(**kwargs):
        return {"ok": True, "user_id": kwargs.get("user_id"), "conversation_id": kwargs.get("conversation_id")}

    with patch.object(server, "execute_full_pipeline", side_effect=fake_pipeline):
        # 1. Valid conversation belonging to buyer A -> 200
        r_own = client.post(
            "/api/search",
            json={"query": "laptop", "conversation_id": conv_a["id"]},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert r_own.status_code == 200
        assert r_own.json()["user_id"] == "buyer_p82_A"
        assert r_own.json()["conversation_id"] == conv_a["id"]

        # 2. Existing conversation belonging to buyer B -> 403
        r_foreign = client.post(
            "/api/search",
            json={"query": "laptop", "conversation_id": conv_b["id"]},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert r_foreign.status_code == 403

        # 3. Nonexistent conversation ID -> 403
        r_missing = client.post(
            "/api/search",
            json={"query": "laptop", "conversation_id": "conv_nonexistent_p82"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert r_missing.status_code == 403

        # 4. Conversation with missing/invalid owner -> 403
        with patch.object(store, "get_conversation", return_value={"id": "conv_orphan", "user_id": ""}):
            r_orphan = client.post(
                "/api/search",
                json={"query": "laptop", "conversation_id": "conv_orphan"},
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            assert r_orphan.status_code == 403


def test_p82_02_image_search_fallback_preserves_buyer_and_ownership():
    """When Browse image search fails with a text query, fallback uses shared internal search with BuyerPrincipal."""
    import base64
    from fastapi.testclient import TestClient
    from artemis.gateway import server
    from backend.identity.buyer_principal import create_buyer_session
    from backend.memory.store import get_store

    store = get_store()
    user_a = store.get_or_create_user("buyer_img_A")
    user_b = store.get_or_create_user("buyer_img_B")
    conv_a = store.create_conversation(user_a["id"])
    conv_b = store.create_conversation(user_b["id"])

    tok_a = create_buyer_session("buyer_img_A", session_id="sess-img-A")
    client = TestClient(server.app)
    dummy_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64).decode()

    captured = {}

    async def fake_pipeline(**kwargs):
        captured.update(kwargs)
        return {"ok": True, "fallback": True, "user_id": kwargs.get("user_id"), "conversation_id": kwargs.get("conversation_id")}

    with patch("backend.ebay.browse_client.BrowseClient.search_by_image", side_effect=RuntimeError("Browse 503")), \
         patch.object(server, "execute_full_pipeline", side_effect=fake_pipeline):
        # Valid own conversation -> fallback succeeds with verified buyer principal
        r = client.post(
            "/api/search_by_image",
            json={
                "image": dummy_b64,
                "query": "HP EliteBook 840",
                "marketplace_id": "EBAY_US",
                "conversation_id": conv_a["id"],
            },
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert r.status_code == 200
        assert r.json()["fallback"] is True
        assert captured["user_id"] == "buyer_img_A"
        assert captured["conversation_id"] == conv_a["id"]

        # Foreign conversation on fallback -> 403
        r_for = client.post(
            "/api/search_by_image",
            json={
                "image": dummy_b64,
                "query": "HP EliteBook 840",
                "marketplace_id": "EBAY_US",
                "conversation_id": conv_b["id"],
            },
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert r_for.status_code == 403


def test_p82_03_currency_aware_price_validation():
    """Missing currency, invalid currency, and currency mismatch must return UNKNOWN, never PASS."""
    from artemis.ebay.validator import ItemValidator

    # Missing currency against USD budget -> UNKNOWN
    p1, _r1, sc1 = ItemValidator.validate_item(
        {"itemId": "c1", "title": "HP EliteBook 840", "price": {"value": "299.99"}},
        {"price_max": 500, "currency": "USD"},
    )
    assert p1 is False
    assert sc1["overall"] == "unknown"

    # EUR price against USD budget -> UNKNOWN (never compared as identical)
    p2, _r2, sc2 = ItemValidator.validate_item(
        {"itemId": "c2", "title": "HP EliteBook 840", "price": {"value": "299.99", "currency": "EUR"}},
        {"price_max": 500, "currency": "USD"},
    )
    assert p2 is False
    assert sc2["overall"] == "unknown"

    # Invalid currency code -> UNKNOWN
    p3, _r3, sc3 = ItemValidator.validate_item(
        {"itemId": "c3", "title": "HP EliteBook 840", "price": {"value": "299.99", "currency": "US_DOLLARS"}},
        {"price_max": 500, "currency": "USD"},
    )
    assert p3 is False
    assert sc3["overall"] == "unknown"

    # Matching EUR on EBAY_DE -> PASS
    p4, _r4, sc4 = ItemValidator.validate_item(
        {"itemId": "c4", "title": "Bosch Drill", "price": {"value": "199.99", "currency": "EUR"}},
        {"price_max": 250, "marketplace_id": "EBAY_DE"},
    )
    assert p4 is True
    assert sc4["overall"] == "pass"


def test_p82_04_no_default_user_device_or_dashboard_bypass():
    """Legacy default_user must NEVER access another buyer's device via /api/device/screen or /ws/dashboard."""
    import base64
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from artemis.gateway import server
    from backend.identity.buyer_principal import create_buyer_session

    victim_sess = SimpleNamespace(
        device_id="victim-phone-99",
        user_id="victim_user_99",
        authenticated_user_id="victim_user_99",
        connected=True,
        model="Pixel 8",
        os_version="14",
        width=1080,
        height=2400,
        sensitive_screen_detected=False,
        manual_control_active=False,
        latest_screenshot_base64=base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode(),
    )
    old_sessions = dict(server.active_sessions)
    server.active_sessions.clear()
    server.active_sessions["victim-phone-99"] = victim_sess

    try:
        tok_default = create_buyer_session("default_user", session_id="sess-default-1")
        client = TestClient(server.app)

        # /api/device/screen must NOT return victim's screenshot to default_user
        r_scr = client.get(
            "/api/device/screen",
            headers={"Authorization": f"Bearer {tok_default}"},
        )
        assert r_scr.status_code == 404

        # /ws/dashboard init must NOT expose victim's device to default_user
        ticket_rec = server.ws_ticket_manager.create_ticket(user_id="default_user", session_id="sess-default-1", channel="DASHBOARD")
        with client.websocket_connect(f"/ws/dashboard?ticket={ticket_rec['ticket']}") as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "init"
            assert init_msg["device"] is None
    finally:
        server.active_sessions.clear()
        server.active_sessions.update(old_sessions)


def test_p82_05_observability_metrics_buyer_scoped_and_admin_gated():
    """Ordinary buyers see only their own scoped metrics; global metrics require explicit admin role."""
    from fastapi.testclient import TestClient
    from artemis.gateway import server
    from backend.identity.buyer_principal import create_buyer_session
    from backend.observability.metrics import QualityMetrics

    QualityMetrics.record_search(120.0, [{"status": "Verified"}], user_id="metrics_buyer_A")
    QualityMetrics.record_search(250.0, [{"status": "Verified"}, {"status": "Verified"}], user_id="metrics_buyer_B")

    tok_a = create_buyer_session("metrics_buyer_A", session_id="sess-mA")
    tok_admin = create_buyer_session("ops_admin_1", session_id="sess-adm")
    client = TestClient(server.app)

    # Buyer A gets strictly their own metrics
    r_buyer = client.get("/api/observability/metrics", headers={"Authorization": f"Bearer {tok_a}"})
    assert r_buyer.status_code == 200
    body = r_buyer.json()
    assert body["scope"] == "buyer"
    assert body["user_id"] == "metrics_buyer_A"
    assert body["metrics"]["total_searches"] >= 1
    assert body["metrics"]["total_searches"] < QualityMetrics.get_summary()["total_searches"]

    # Ordinary buyer requesting global scope -> 403
    r_forbidden = client.get("/api/observability/metrics?scope=global", headers={"Authorization": f"Bearer {tok_a}"})
    assert r_forbidden.status_code == 403

    # Explicit admin requesting global scope -> 200
    with patch.dict(os.environ, {"ARTEMIS_ADMIN_USER_IDS": "ops_admin_1"}, clear=False):
        r_admin = client.get("/api/observability/metrics?scope=global", headers={"Authorization": f"Bearer {tok_admin}"})
        assert r_admin.status_code == 200
        assert r_admin.json()["scope"] == "global"


# ---------------------------------------------------------------------------
# Phase 8.3 — ISO-4217 Currency & Real Pipeline Observability Integration
# ---------------------------------------------------------------------------

def test_p83_01_invalid_iso4217_currency_rejected_even_when_matching():
    """Unknown 3-letter codes like ZZZ must return UNKNOWN even when both item and request use ZZZ."""
    from artemis.ebay.validator import ItemValidator

    # ZZZ on both item and requested constraint -> MUST be UNKNOWN, never PASS
    p_zzz, _r_zzz, sc_zzz = ItemValidator.validate_item(
        {"itemId": "z1", "title": "HP EliteBook 840", "price": {"value": "299.99", "currency": "ZZZ"}},
        {"price_max": 500, "currency": "ZZZ"},
    )
    assert p_zzz is False
    assert sc_zzz["overall"] == "unknown"

    # ZZZ on item with USD constraint -> UNKNOWN
    p_zzz2, _r_zzz2, sc_zzz2 = ItemValidator.validate_item(
        {"itemId": "z2", "title": "HP EliteBook 840", "price": {"value": "299.99", "currency": "ZZZ"}},
        {"price_max": 500, "currency": "USD"},
    )
    assert p_zzz2 is False
    assert sc_zzz2["overall"] == "unknown"

    # Valid ISO-4217 GBP matching GBP -> PASS
    p_gbp, _r_gbp, sc_gbp = ItemValidator.validate_item(
        {"itemId": "z3", "title": "HP EliteBook 840", "price": {"value": "299.99", "currency": "GBP"}},
        {"price_max": 500, "currency": "GBP"},
    )
    assert p_gbp is True
    assert sc_gbp["overall"] == "pass"


@pytest.mark.asyncio
async def test_p83_02_real_pipeline_populates_buyer_scoped_metrics_and_traces():
    """Real execute_full_pipeline runs must populate buyer-scoped metrics and traces with strict isolation."""
    from fastapi.testclient import TestClient
    from artemis.gateway import server
    from artemis.gateway.pipeline import execute_full_pipeline
    from backend.identity.buyer_principal import create_buyer_session
    from backend.observability.metrics import QualityMetrics
    from backend.observability.trace_logger import TraceLogger

    uid_a = "p83_real_buyer_A"
    uid_b = "p83_real_buyer_B"
    before_a = QualityMetrics.get_summary(user_id=uid_a)["total_searches"]
    before_b = QualityMetrics.get_summary(user_id=uid_b)["total_searches"]

    fake_browse_res = {
        "items": [
            {
                "itemId": "v1|p83-item-1|0",
                "title": "HP EliteBook 840 G6 14 inch Laptop 16GB RAM 512GB SSD",
                "price": {"value": "399.00", "currency": "USD"},
                "condition": "Used",
                "conditionId": "3000",
                "itemWebUrl": "https://www.ebay.com/itm/1234567890",
            }
        ],
        "total": 1,
        "refinements": {},
    }

    with patch("artemis.gateway.pipeline.ebay_client.search", new=AsyncMock(return_value=fake_browse_res)):
        await execute_full_pipeline(
            query="used HP EliteBook 840 G6 laptop 16GB RAM 512GB SSD under $500 for office work",
            price_max=500.0,
            category_id="177",
            source="web",
            session_id="p83-real-sess-A",
            user_id=uid_a,
        )
        await execute_full_pipeline(
            query="used ThinkPad T14 laptop 16GB RAM 512GB SSD under $600 for office work",
            price_max=600.0,
            category_id="177",
            source="web",
            session_id="p83-real-sess-B",
            user_id=uid_b,
        )

    tok_a = create_buyer_session(uid_a, session_id="p83-real-sess-A")
    tok_b = create_buyer_session(uid_b, session_id="p83-real-sess-B")
    client = TestClient(server.app)

    # 1. Buyer-scoped metrics incremented by real pipeline runs
    m_a = client.get("/api/observability/metrics", headers={"Authorization": f"Bearer {tok_a}"})
    m_b = client.get("/api/observability/metrics", headers={"Authorization": f"Bearer {tok_b}"})
    assert m_a.status_code == 200
    assert m_b.status_code == 200
    assert m_a.json()["metrics"]["total_searches"] >= before_a + 1
    assert m_b.json()["metrics"]["total_searches"] >= before_b + 1

    # 2. Buyer-scoped traces populated by real pipeline and strictly isolated
    t_a = client.get("/api/observability/traces", headers={"Authorization": f"Bearer {tok_a}"})
    t_b = client.get("/api/observability/traces", headers={"Authorization": f"Bearer {tok_b}"})
    assert t_a.status_code == 200
    assert t_b.status_code == 200

    traces_a = t_a.json()["traces"]
    traces_b = t_b.json()["traces"]
    assert len(traces_a) >= 1
    assert len(traces_b) >= 1
    assert all(tr.get("user_id") == uid_a for tr in traces_a)
    assert all(tr.get("user_id") == uid_b for tr in traces_b)
    assert not any(tr.get("user_id") == uid_b for tr in traces_a)
    assert not any(tr.get("user_id") == uid_a for tr in traces_b)

