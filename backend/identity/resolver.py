"""Authoritative User Identity and Connection Resolver.

Implements strict four-way separation of identifiers (Blueprint Issue 1 & Audit):
- ``user_id``: Persistent identity of the human or anonymous guest across sessions.
- ``device_id``: Long-lived identifier of the physical Android phone or emulator hardware.
- ``session_id``: Ephemeral connection / active interaction lifetime (30-minute sliding TTL).
- ``conversation_id``: Persistent chat thread recording turns and shopping tasks.

Security and continuity rules:
1. An unverified ``x-user-id`` header alone does NOT grant ``is_authenticated=True``.
   Authentication requires a verified auth token or explicit application credentials.
2. Guest / anonymous continuity: Mobile hardware identifiers (device_id) or browser
   cookies map deterministically to stable guest identities, preventing memory loss
   across requests.
3. Developer override: ``DEV_USER_ID`` environment variable enables single-tester workflows.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional

from artemis.core.logger import get_logger

logger = get_logger("identity_resolver")

DEV_USER_ID_ENV: str = "DEV_USER_ID"
DEFAULT_DEV_USER_ID: str = "test_user_001"


@dataclass(frozen=True)
class ResolvedIdentity:
    """Canonical four-way identity descriptor."""
    user_id: str
    device_id: Optional[str]
    session_id: str
    conversation_id: str
    is_authenticated: bool = False
    source: str = "anonymous"  # "auth_token", "dev_override", "client_uuid", "cookie", "stable_guest", "anonymous"


class IdentityResolver:
    """Resolves and validates user, device, session, and conversation identities."""

    @classmethod
    def resolve(
        cls,
        explicit_user_id: Optional[str] = None,
        phone_session: Optional[Any] = None,
        session_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
        cookies: Optional[Dict[str, str]] = None,
        query_params: Optional[Dict[str, str]] = None,
        store: Optional[Any] = None,
    ) -> ResolvedIdentity:
        """Resolve all 4 orthogonal identifiers with strict security and continuity rules."""
        headers = headers or {}
        cookies = cookies or {}
        query_params = query_params or {}

        # ---------------------------------------------------------------------
        # 1. Resolve user_id & authentication status
        # ---------------------------------------------------------------------
        user_id: Optional[str] = None
        is_auth = False
        source = "anonymous"

        # (a) Authenticated user: verified bearer/gateway token or verified server session
        auth_header = headers.get("authorization") or headers.get("x-auth-token")
        verified_token = False
        from artemis.core.config import settings
        expected_token = getattr(settings, "GATEWAY_AUTH_TOKEN", None) or os.environ.get("GATEWAY_AUTH_TOKEN")

        if auth_header and expected_token:
            clean_token = auth_header.strip()
            if clean_token.lower().startswith("bearer "):
                clean_token = clean_token[7:].strip()
            if clean_token == expected_token:
                verified_token = True

        if verified_token:
            # Gateway-level secret authenticates a *service*, not an individual
            # shopper. Never promote a claimed x-user-id into a buyer principal.
            # Buyer authentication must come from a separate verified session.
            user_id = f"gateway_service_{hashlib.sha256(expected_token.encode()).hexdigest()[:12]}"
            is_auth = False
            source = "gateway_service_not_buyer"
        elif explicit_user_id and explicit_user_id.strip():
            # Explicit user identifier without verified credential is an unverified claimed ID
            user_id = explicit_user_id.strip()
            is_auth = False
            source = "unverified_explicit"

        # (b) DEV_USER_ID environment override (for single tester / developer workflows)
        if not user_id:
            dev_env = os.environ.get(DEV_USER_ID_ENV, "").strip()
            if dev_env:
                user_id = dev_env
                is_auth = False
                source = "dev_override"

        # (c) Client persistent UUID (mobile app local storage or browser visitor cookie)
        if not user_id:
            client_uid = (
                headers.get("x-client-user-id")
                or query_params.get("client_user_id")
                or cookies.get("visitor_user_id")
                or cookies.get("user_uuid")
            )
            if client_uid and client_uid.strip():
                user_id = client_uid.strip()
                source = "client_uuid"

        # (d) Unverified header identification (never automatically trusted as authenticated)
        if not user_id and headers.get("x-user-id"):
            raw_h = headers["x-user-id"].strip()
            if raw_h:
                user_id = raw_h
                is_auth = False
                source = "unverified_header"

        # (e) Guest continuity via connected device or browser session
        if not user_id:
            dev_id = getattr(phone_session, "device_id", None) if phone_session else (
                headers.get("x-device-id") or query_params.get("device_id")
            )
            if dev_id and dev_id.strip():
                dev_hash = hashlib.sha256(str(dev_id).strip().encode()).hexdigest()[:12]
                user_id = f"guest_dev_{dev_hash}"
                source = "stable_guest"

        if not user_id and session_id and session_id.strip():
            sess_hash = hashlib.sha256(session_id.strip().encode()).hexdigest()[:12]
            user_id = f"guest_sess_{sess_hash}"
            source = "stable_guest"

        # (f) Ultimate Fallback: Stable pseudonymous UUID
        if not user_id:
            user_id = f"anon_user_{uuid.uuid4().hex[:12]}"
            source = "anonymous"

        # ---------------------------------------------------------------------
        # 2. Resolve device_id (Hardware / Emulator identifier only)
        # ---------------------------------------------------------------------
        device_id: Optional[str] = None
        if phone_session and hasattr(phone_session, "device_id") and phone_session.device_id:
            device_id = str(phone_session.device_id)
        else:
            device_id = (
                headers.get("x-device-id")
                or query_params.get("device_id")
                or (f"device-{phone_session.session_id}" if phone_session and hasattr(phone_session, "session_id") else None)
            )

        # ---------------------------------------------------------------------
        # 3. Resolve session_id (Temporary connection identifier, 30-min sliding)
        # ---------------------------------------------------------------------
        resolved_session_id: str
        if phone_session and hasattr(phone_session, "session_id") and phone_session.session_id:
            resolved_session_id = str(phone_session.session_id)
        elif session_id and session_id.strip():
            resolved_session_id = session_id.strip()
        else:
            resolved_session_id = (
                cookies.get("shopping_session")
                or headers.get("x-session-id")
                or query_params.get("session_id")
                or f"sess_{uuid.uuid4().hex[:12]}"
            )

        # ---------------------------------------------------------------------
        # 4. Resolve conversation_id (Persistent thread identifier)
        # ---------------------------------------------------------------------
        resolved_conversation_id: str
        if conversation_id and conversation_id.strip():
            resolved_conversation_id = conversation_id.strip()
        elif headers.get("x-conversation-id"):
            resolved_conversation_id = headers["x-conversation-id"].strip()
        elif query_params.get("conversation_id"):
            resolved_conversation_id = query_params["conversation_id"].strip()
        else:
            if store is not None:
                try:
                    user_rec = store.get_or_create_user(user_id)
                    conv = store.get_or_create_conversation(user_rec["id"], title="Shopping Assistant")
                    resolved_conversation_id = conv["id"]
                except Exception as e:
                    logger.debug(f"Could not get_or_create_conversation from store: {e}")
                    resolved_conversation_id = f"conv_{user_id}"
            else:
                resolved_conversation_id = f"conv_{user_id}"

        return ResolvedIdentity(
            user_id=user_id,
            device_id=device_id,
            session_id=resolved_session_id,
            conversation_id=resolved_conversation_id,
            is_authenticated=is_auth,
            source=source,
        )
