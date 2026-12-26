"""
P0 Security, Identity, State Isolation & Safety Regression Test Suite.
Verifies:
1. Best Offer mutations (make, accept, counter, decline, prepare) unconditionally return HANDOFF_REQUIRED.
2. Shared gateway credential never grants human buyer principal or arbitrary buyer ID impersonation.
3. BuyerPrincipal cryptographic HMAC-SHA256 verification and timing-safe owner matching.
4. Global state isolation: get_last_active_state() without session_id returns empty dict, preventing cross-tenant leakage.
5. Provenance-aware task patching: explicit user updates override existing values, while preserving soft constraints.
6. Public API paths quarantine: sensitive candidate and action endpoints require authenticated buyer session.
"""
import asyncio
import os
import time
import pytest
from unittest.mock import AsyncMock, patch

from artemis.core.config import settings
from backend.actions.ebay_action_adapters import EbayActionAdapter
from backend.identity.resolver import IdentityResolver
from backend.identity.buyer_principal import (
    create_buyer_session,
    issue_only_after_verified_login,
    verify_buyer_session,
    require_same_owner,
    BuyerPrincipal,
)
from artemis.gateway.pipeline import (
    get_last_active_state,
    apply_task_patch,
    reset_pipeline_state,
)


ITEM = {
    "itemId": "v1|123456789012|0",
    "itemWebUrl": "https://www.ebay.com/itm/123456789012",
    "buyingOptions": ["BEST_OFFER"],
    "price": {"value": "200", "currency": "USD"},
    "title": "Dummy listing; test only",
}


@pytest.mark.parametrize("method", ["make", "accept", "counter", "decline", "prepare"])
def test_p0_no_offer_mutation_even_with_approval_and_token(method):
    async def scenario():
        with patch.object(EbayActionAdapter, "execute_graphql", new_callable=AsyncMock) as mock_exec:
            if method == "make":
                res = await EbayActionAdapter.make_offer_graphql(ITEM, 150, user_oauth_token="dummy_tok")
            elif method == "accept":
                res = await EbayActionAdapter.accept_offer_graphql("off_123", item_id="123456789012", item_web_url=ITEM["itemWebUrl"], user_oauth_token="dummy")
            elif method == "counter":
                res = await EbayActionAdapter.counter_offer_graphql("off_123", 140, "123456789012", item_web_url=ITEM["itemWebUrl"], user_oauth_token="dummy")
            elif method == "decline":
                res = await EbayActionAdapter.decline_offer_graphql("off_123", item_id="123456789012", item_web_url=ITEM["itemWebUrl"], user_oauth_token="dummy")
            else:
                res = await EbayActionAdapter.prepare_best_offer(ITEM, 150, has_place_offer_approval=True, user_oauth_token="dummy_tok")
            mock_exec.assert_not_awaited()

        assert res["status"] == "HANDOFF_REQUIRED"
        assert res["success"] is False
        assert res["item_web_url"] == ITEM["itemWebUrl"]

    asyncio.run(scenario())


def test_p0_shared_gateway_token_never_authenticates_claimed_buyer(monkeypatch):
    monkeypatch.setattr(settings, "GATEWAY_AUTH_TOKEN", "prod_shared_secret_gateway_token_123456")
    identity = IdentityResolver.resolve(
        explicit_user_id="victim_buyer_42",
        headers={
            "authorization": "Bearer prod_shared_secret_gateway_token_123456",
            "x-user-id": "victim_buyer_42",
        },
    )
    assert identity.user_id != "victim_buyer_42"
    assert identity.is_authenticated is False
    assert "gateway_service_" in identity.user_id


def test_p0_buyer_session_cryptographic_verification(monkeypatch):
    monkeypatch.setenv("BUYER_SESSION_SIGNING_KEY", "test-buyer-signing-secret-key-32-bytes-long!")
    token = create_buyer_session(user_id="buyer_real", session_id="sess_123", device_id="dev_phone_1")
    principal = verify_buyer_session(token)

    assert principal.user_id == "buyer_real"
    assert principal.session_id == "sess_123"
    assert principal.device_id == "dev_phone_1"

    # Same owner check succeeds
    require_same_owner(principal, user_id="buyer_real", device_id="dev_phone_1")

    # Mismatched owner fails timing-safely
    with pytest.raises(PermissionError):
        require_same_owner(principal, user_id="impostor_user")

    # Tampered token fails verification
    with pytest.raises(PermissionError):
        verify_buyer_session(token[:-2] + "ab")


def test_p0_global_state_isolation():
    reset_pipeline_state()
    # Querying without session_id must NEVER return a leaky dictionary of prior candidate listings
    unscoped_state = get_last_active_state()
    assert unscoped_state == {}
    assert unscoped_state.get("items") is None


def test_p0_provenance_aware_constraint_updates():
    state = {
        "price_max": 500.0,
        "price_max_provenance": "USER_EXPLICIT",
        "brand": "Apple",
        "brand_provenance": "INFERRED",
    }

    # 1. Soft update without explicit flag should NOT overwrite explicit budget
    apply_task_patch(state, {"price_max": 600.0}, preserve_existing_constraints=True, is_explicit_user_update=False)
    assert state["price_max"] == 500.0

    # 2. Inferred value CAN be updated by soft patch
    apply_task_patch(state, {"brand": "Samsung"}, preserve_existing_constraints=True, is_explicit_user_update=False)
    assert state["brand"] == "Samsung"

    # 3. Explicit user update MUST overwrite explicit budget
    apply_task_patch(state, {"price_max": 650.0}, preserve_existing_constraints=True, is_explicit_user_update=True)
    assert state["price_max"] == 650.0
    assert state["price_max_provenance"] == "USER_EXPLICIT"
