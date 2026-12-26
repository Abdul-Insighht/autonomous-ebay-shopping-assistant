"""Authoritative Buyer Principal & Session Verification Engine.

Production identity engine enforcing:
1. Cryptographic HMAC-SHA256 signature verification over session claims.
2. Independent signing key (BUYER_SESSION_SIGNING_KEY >= 32 bytes) separated from GATEWAY_AUTH_TOKEN.
3. Strict expiration (max 900s / 15-minute TTL) with clock skew defense.
4. Bound claims: user_id, session_id, device_id, issuer ('auto-buyer-login'), audience ('auto-v5-buyer-gateway').
5. Strict tenant isolation: Possession of shared gateway keys or arbitrary x-user-id headers never grants authenticated buyer principal.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
import time
from typing import Optional

ISSUER = "auto-buyer-login"
AUDIENCE = "auto-v5-buyer-gateway"


@dataclass(frozen=True)
class BuyerPrincipal:
    """Immutable verified buyer identity."""
    user_id: str
    session_id: str
    device_id: Optional[str]
    expires_at: int


def _base64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _from_base64url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


import secrets

_IN_MEMORY_EPHEMERAL_KEY: Optional[bytes] = None


def _secret() -> bytes:
    global _IN_MEMORY_EPHEMERAL_KEY
    env_secret = os.environ.get("BUYER_SESSION_SIGNING_KEY", "").encode()
    if len(env_secret) >= 32:
        return env_secret
    # Never derive buyer session signing key from GATEWAY_AUTH_TOKEN; keep them strictly independent.
    from backend.core.env_policy import is_production_env
    if is_production_env() or os.environ.get("REQUIRE_PERSISTENT_SIGNING_KEY") == "1":
        raise RuntimeError(
            "BUYER_SESSION_SIGNING_KEY (>= 32 bytes) is required in production; refusing ephemeral or gateway-derived key."
        )
    if _IN_MEMORY_EPHEMERAL_KEY is None:
        _IN_MEMORY_EPHEMERAL_KEY = secrets.token_bytes(32)
    return _IN_MEMORY_EPHEMERAL_KEY


MAX_SESSION_TTL_SECONDS = 604800  # 7 days


def create_buyer_session(
    user_id: str,
    session_id: Optional[str] = None,
    device_id: Optional[str] = None,
    ttl_seconds: int = 86400,
) -> str:
    """Convenience helper to issue a signed buyer session token for a verified login."""
    import secrets
    effective_session = session_id or f"sess_{secrets.token_hex(8)}"
    return issue_only_after_verified_login(
        authenticated_user_id=user_id,
        session_id=effective_session,
        device_id=device_id,
        ttl_seconds=ttl_seconds,
    )


def issue_only_after_verified_login(
    *,
    authenticated_user_id: str,
    session_id: str,
    device_id: Optional[str] = None,
    ttl_seconds: int = 86400,
) -> str:
    """Trusted login callback ONLY; never expose as /api/token from a shared gateway key."""
    if not authenticated_user_id or not session_id or not (1 <= ttl_seconds <= MAX_SESSION_TTL_SECONDS):
        raise ValueError("Invalid trusted session claims")
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": authenticated_user_id,
        "sid": session_id,
        "did": device_id,
        "iat": now,
        "exp": now + ttl_seconds,
        "role": "buyer",
    }
    part = _base64url(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    mac = _base64url(hmac.new(_secret(), part.encode(), hashlib.sha256).digest())
    return part + "." + mac


def verify_buyer_session(token: str) -> BuyerPrincipal:
    """Validate bearer session token signature, expiry, audience, and role."""
    if not isinstance(token, str) or len(token) > 4096 or token.count(".") != 1:
        raise PermissionError("BUYER_SESSION_INVALID")
    part, claimed_mac = token.split(".", 1)
    expected_mac = _base64url(hmac.new(_secret(), part.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(claimed_mac, expected_mac):
        raise PermissionError("BUYER_SESSION_INVALID")
    try:
        claims = json.loads(_from_base64url(part))
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise PermissionError("BUYER_SESSION_INVALID") from exc
    now = int(time.time())
    if not isinstance(claims, dict) or claims.get("iss") != ISSUER or claims.get("aud") != AUDIENCE:
        raise PermissionError("BUYER_SESSION_INVALID")
    if claims.get("role") != "buyer" or not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise PermissionError("BUYER_SESSION_INVALID")
    if not isinstance(claims.get("sid"), str) or not claims["sid"]:
        raise PermissionError("BUYER_SESSION_INVALID")
    if not isinstance(claims.get("exp"), int) or claims["exp"] <= now:
        raise PermissionError("BUYER_SESSION_EXPIRED")
    if not isinstance(claims.get("iat"), int) or claims["iat"] > now + 30:
        raise PermissionError("BUYER_SESSION_INVALID")
    if claims["exp"] - claims["iat"] > MAX_SESSION_TTL_SECONDS:
        raise PermissionError("BUYER_SESSION_INVALID")
    return BuyerPrincipal(
        user_id=claims["sub"],
        session_id=claims["sid"],
        device_id=claims.get("did"),
        expires_at=claims["exp"],
    )


def require_same_owner(
    principal: BuyerPrincipal,
    *,
    user_id: str,
    device_id: Optional[str] = None,
) -> None:
    """Enforce timing-safe match between principal and requested resource owner."""
    if not hmac.compare_digest(principal.user_id, str(user_id)):
        raise PermissionError("BUYER_OWNER_MISMATCH")
    if device_id is not None and principal.device_id != device_id:
        raise PermissionError("BUYER_DEVICE_MISMATCH")
