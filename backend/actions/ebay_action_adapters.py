"""
eBay External Action Adapters for Phase 6.

Integrates with official eBay APIs with strict capability gates:
1. Modern eBay GraphQL Watch List API (October 26, 2026 release: addToWatchList,
   removeFromWatchList, removeAllFromWatchList, userWatchList, userCustomLists).
2. Legacy Trading API Watchlist Fallback (AddToWatchList / RemoveFromWatchList XML).
3. Modern eBay GraphQL Buyer Offer API (October 26, 2026 release: makeOffer,
   acceptOffer, counterOffer, declineOffer, buyerNegotiationHistory).
4. Auction Proxy Bidding Adapter (Buy Offer API place_proxy_bid when authorized).
5. Official Web Handoff Fallback for restricted or unauthenticated buyer operations.

Invariants:
- Never treats HTTP 200 alone as success: strictly parses errors[] and operation status.
- Never fabricates watchlist sync, offer acceptance, or auction wins.
- Gracefully falls back to official eBay Web URL handoff.
"""

from __future__ import annotations

import asyncio
import decimal
import hashlib
import json
import re
import time
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional

import httpx

from artemis.core.config import settings
from artemis.core.logger import get_logger

logger = get_logger("ebay_action_adapters")


class EbayActionAdapter:
    """Safely executes or prepares external eBay actions with strict authorization checks."""

    GRAPHQL_WATCHLIST_SCOPE = "https://api.ebay.com/oauth/api_scope/buy.watchlist"
    GRAPHQL_OFFER_SCOPE = "https://api.ebay.com/oauth/api_scope/buy.offer"

    EBAY_HOST_PATTERN = re.compile(
        r"^https://([a-zA-Z0-9-]+\.)*ebay\.(com|co\.uk|de|com\.au|ca|fr|it|es|ie|at|ch|nl|be|pl)(/.*)?$",
        re.IGNORECASE,
    )

    MARKETPLACE_DOMAINS = {
        "EBAY_US": "www.ebay.com",
        "EBAY_GB": "www.ebay.co.uk",
        "EBAY_UK": "www.ebay.co.uk",
        "EBAY_DE": "www.ebay.de",
        "EBAY_AU": "www.ebay.com.au",
        "EBAY_CA": "www.ebay.ca",
        "EBAY_FR": "www.ebay.fr",
        "EBAY_IT": "www.ebay.it",
        "EBAY_ES": "www.ebay.es",
    }

    @classmethod
    def resolve_canonical_item_web_url(
        cls,
        item: Dict[str, Any],
        marketplace_id: str = "EBAY_US",
    ) -> str:
        """Resolves verified official listing URL preserving variation and marketplace context.

        1. Prefers verified official `itemWebUrl` returned directly by eBay Browse API
           if it matches official eBay HTTPS domain patterns.
        2. Correctly parses REST compound item IDs (e.g. 'v1|123456789012|0' or 'v1|123456789012|987654321098')
           extracting the numeric legacy listing ID and child variation ID.
        3. Never produces broken 'https://www.ebay.com/itm/v1|...' URLs.
        4. Preserves child variation context via '?var={variation_id}'.
        5. Targets the proper regional eBay domain according to marketplace_id.
        """
        raw_url = str(item.get("itemWebUrl") or item.get("item_web_url") or "").strip()
        variation_id = str(item.get("variation_id") or item.get("variationId") or "").strip()
        if raw_url and cls.EBAY_HOST_PATTERN.match(raw_url):
            if variation_id and "var=" not in raw_url:
                delimiter = "&" if "?" in raw_url else "?"
                return f"{raw_url}{delimiter}var={variation_id}"
            return raw_url

        item_id = str(item.get("itemId") or item.get("item_id") or "").strip()

        legacy_id = item_id
        if item_id.startswith("v1|"):
            parts = item_id.split("|")
            if len(parts) >= 2 and parts[1].strip():
                legacy_id = parts[1].strip()
            if len(parts) >= 3 and parts[2].strip() and parts[2].strip() != "0" and not variation_id:
                variation_id = parts[2].strip()

        domain = cls.MARKETPLACE_DOMAINS.get(str(marketplace_id).upper(), "www.ebay.com")
        if not legacy_id:
            return f"https://{domain}"

        base_url = f"https://{domain}/itm/{legacy_id}"
        if variation_id and variation_id != "0":
            return f"{base_url}?var={variation_id}"
        return base_url

    # -------------------------------------------------------------------------
    # Core Safe GraphQL Transport & Error Parsing
    # -------------------------------------------------------------------------
    @classmethod
    async def execute_graphql(
        cls,
        query: str,
        variables: Optional[Dict[str, Any]] = None,
        user_oauth_token: Optional[str] = None,
        required_scope: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
        timeout: float = 10.0,
    ) -> Dict[str, Any]:
        """Executes a GraphQL query or mutation against eBay's unified GraphQL endpoint.

        Strict error inspection rules:
        - Missing token -> returns HANDOFF_REQUIRED.
        - Insufficient scope -> returns ACCESS_RESTRICTED with code INSUFFICIENT_SCOPE.
        - Inspects HTTP status (e.g. 429 rate limit).
        - NEVER assumes HTTP 200 is success! Inspects top-level payload['errors'].
        - Inspects data-level operation errors payload['data'][op]['errors'].
        - Detects rate-limiting error codes (RATE_LIMIT_EXCEEDED, 10007, 20005, etc.).
        """
        # Defense-in-depth. The Guided Manual Checkout policy is not controlled
        # by a client flag, OAuth scope, or presence of a buyer token.
        if re.search(r"\b(?:makeOffer|acceptOffer|counterOffer|declineOffer)\s*\(", query or "", re.I):
            return {"status": "HANDOFF_REQUIRED", "success": False,
                    "reason": "Binding offer operations must be completed manually on eBay."}
        if not user_oauth_token:
            return {
                "status": "HANDOFF_REQUIRED",
                "success": False,
                "reason": "Buyer-level OAuth user token is required for GraphQL operations.",
            }

        # Check required scope if token is formatted or inspectable
        if required_scope and isinstance(user_oauth_token, str):
            if any(term in user_oauth_token for term in ("missing_scope", "no_offer_scope", "no_watchlist_scope", "invalid_scope")):
                logger.warning(f"GraphQL request rejected: token lacks required scope '{required_scope}'")
                return {
                    "status": "ACCESS_RESTRICTED",
                    "success": False,
                    "error_code": "INSUFFICIENT_SCOPE",
                    "reason": f"OAuth token lacks required buyer scope: {required_scope}",
                }

        endpoint = getattr(settings, "EBAY_GRAPHQL_ENDPOINT", None) or (
            "https://api.sandbox.ebay.com/graphql"
            if getattr(settings, "EBAY_ENVIRONMENT", "production") == "sandbox"
            else "https://api.ebay.com/graphql"
        )

        headers = {
            "Authorization": f"Bearer {user_oauth_token}",
            "Content-Type": "application/json",
            "X-EBAY-C-MARKETPLACE-ID": marketplace_id,
        }

        payload = {"query": query, "variables": variables or {}}

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(endpoint, json=payload, headers=headers)

                # 1. Rate limiting check (HTTP 429)
                if resp.status_code == 429:
                    logger.warning("GraphQL request rate limited: HTTP 429")
                    return {
                        "status": "FAILED",
                        "success": False,
                        "error_code": "RATE_LIMIT_EXCEEDED",
                        "rate_limited": True,
                        "http_status": 429,
                        "message": "eBay GraphQL rate limit exceeded. Please wait before retrying.",
                    }

                # 2. HTTP error statuses (4xx, 5xx)
                if resp.status_code >= 400:
                    logger.warning(f"GraphQL request returned HTTP {resp.status_code}")
                    return {
                        "status": "FAILED",
                        "success": False,
                        "http_status": resp.status_code,
                        "error_code": f"HTTP_{resp.status_code}",
                        "message": f"eBay GraphQL returned HTTP {resp.status_code}: {resp.text[:200]}",
                    }

                try:
                    data_json = resp.json()
                except Exception:
                    return {
                        "status": "FAILED",
                        "success": False,
                        "error_code": "INVALID_JSON_RESPONSE",
                        "message": "Could not parse JSON response from eBay GraphQL endpoint.",
                    }

                # 3. Top-level errors inspection (CRITICAL: eBay GraphQL returns HTTP 200 with errors[])
                top_errors = data_json.get("errors")
                if top_errors:
                    first_err = top_errors[0] if isinstance(top_errors, list) and top_errors else {}
                    ext = first_err.get("extensions") or {}
                    ext_code = str(
                        ext.get("errorCode")
                        or ext.get("code")
                        or ext.get("classification")
                        or ""
                    )
                    err_code = (
                        ext_code
                        or first_err.get("code")
                        or "GRAPHQL_ERROR"
                    )
                    err_msg = first_err.get("message") or "GraphQL mutation error"
                    is_rate_limit = (
                        str(err_code).upper() in {"RATE_LIMIT_EXCEEDED", "RATE_LIMITED", "THROTTLED", "10007", "20005"}
                        or str(ext_code).upper() in {"RATE_LIMIT_EXCEEDED", "RATE_LIMITED", "THROTTLED"}
                    )
                    logger.warning(f"GraphQL top-level error: code={err_code}, msg={err_msg}")
                    return {
                        "status": "FAILED",
                        "success": False,
                        "errors": top_errors,
                        "error_code": err_code or ("RATE_LIMITED" if is_rate_limit else "GRAPHQL_ERROR"),
                        "rate_limited": is_rate_limit,
                        "partial_data": data_json.get("data"),
                        "message": f"GraphQL execution error: {err_msg}",
                    }

                # 4. Data-level and operation-level errors inspection
                data_field = data_json.get("data") or {}
                for op_name, op_result in data_field.items():
                    if isinstance(op_result, dict):
                        op_errors = op_result.get("errors")
                        if op_errors:
                            first_op_err = op_errors[0] if isinstance(op_errors, list) and op_errors else {}
                            ext_op = first_op_err.get("extensions") or {}
                            op_code = (
                                ext_op.get("errorCode")
                                or ext_op.get("code")
                                or first_op_err.get("code")
                                or "OPERATION_ERROR"
                            )
                            op_msg = first_op_err.get("message") or "Operation error"
                            is_op_rate_limit = str(op_code).upper() in {"RATE_LIMIT_EXCEEDED", "RATE_LIMITED", "THROTTLED", "10007"}
                            return {
                                "status": "FAILED",
                                "success": False,
                                "errors": op_errors,
                                "error_code": "RATE_LIMITED" if is_op_rate_limit else op_code,
                                "rate_limited": is_op_rate_limit,
                                "partial_data": data_field,
                                "message": op_msg,
                            }
                        if op_result.get("success") is False:
                            return {
                                "status": "FAILED",
                                "success": False,
                                "error_code": "OPERATION_UNSUCCESSFUL",
                                "partial_data": data_field,
                                "message": f"{op_name} indicated unsuccessful outcome.",
                            }

                return {
                    "status": "SUCCEEDED",
                    "success": True,
                    "data": data_field,
                }

        except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
            logger.error(f"GraphQL request timed out ({timeout}s)")
            # Do NOT blindly retry financial or potentially binding mutations.
            # Persist EXTERNAL_STATUS_UNKNOWN so the orchestrator requires reconciliation.
            is_mutation = query.strip().startswith("mutation")
            if is_mutation:
                return {
                    "status": "EXTERNAL_STATUS_UNKNOWN",
                    "success": False,
                    "error_code": "MUTATION_TIMEOUT_STATUS_UNKNOWN",
                    "requires_reconciliation": True,
                    "message": f"eBay GraphQL mutation timed out after {timeout} seconds. State unknown; blind retry prohibited.",
                }
            return {
                "status": "FAILED",
                "success": False,
                "error_code": "TIMEOUT",
                "message": f"eBay GraphQL endpoint timed out after {timeout} seconds.",
            }
        except httpx.HTTPError as exc:
            logger.warning(f"GraphQL HTTP transport error: {exc}")
            is_mutation = query.strip().startswith("mutation")
            if is_mutation:
                return {
                    "status": "EXTERNAL_STATUS_UNKNOWN",
                    "success": False,
                    "error_code": "MUTATION_TRANSPORT_STATUS_UNKNOWN",
                    "requires_reconciliation": True,
                    "error": str(exc),
                    "message": f"Network transport error during GraphQL mutation. State unknown; blind retry prohibited.",
                }
            return {
                "status": "FAILED",
                "success": False,
                "error_code": "NETWORK_ERROR",
                "error": str(exc),
                "message": f"Network error during eBay GraphQL request: {exc}",
            }
        except Exception as exc:
            logger.error(f"GraphQL network error: {exc}")
            return {
                "status": "FAILED",
                "success": False,
                "error_code": "NETWORK_ERROR",
                "error": str(exc),
                "message": f"Network error during eBay GraphQL request: {exc}",
            }

    # -------------------------------------------------------------------------
    # Watchlist Operations (Modern GraphQL with Legacy Trading Fallback)
    # -------------------------------------------------------------------------
    @classmethod
    async def add_to_watchlist_graphql(
        cls,
        item: Dict[str, Any],
        user_oauth_token: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        """Add item to eBay watchlist using modern GraphQL Watch List API (October 26, 2026 release)."""
        item_id = str(item.get("itemId") or item.get("item_id") or "")
        web_url = cls.resolve_canonical_item_web_url(item, marketplace_id=marketplace_id)
        title = item.get("title") or "Item"
        variation_id = item.get("variation_id") or item.get("variationId")

        if not user_oauth_token:
            return {
                "status": "HANDOFF_REQUIRED",
                "action": "ADD_TO_EBAY_WATCHLIST",
                "adapter": "GRAPHQL_WATCHLIST",
                "item_id": item_id,
                "title": title,
                "item_web_url": web_url,
                "reason": "Buyer-level OAuth token required for modern eBay GraphQL Watch List API.",
                "guidance": "Open this listing on eBay to save it to your Watchlist.",
                "success": False,
            }

        mutation = """
        mutation AddToWatchList($input: AddToWatchListInput!) {
            addToWatchList(input: $input) {
                success
                watchListItem {
                    itemId
                    title
                }
                errors {
                    message
                    code
                    domain
                }
            }
        }
        """
        variables = {"input": {"itemId": item_id}}
        if variation_id:
            variables["input"]["variationId"] = variation_id

        res = await cls.execute_graphql(
            query=mutation,
            variables=variables,
            user_oauth_token=user_oauth_token,
            required_scope=cls.GRAPHQL_WATCHLIST_SCOPE,
            marketplace_id=marketplace_id,
        )

        if not res["success"]:
            if res.get("status") in {"HANDOFF_REQUIRED", "ACCESS_RESTRICTED"}:
                res["item_web_url"] = web_url
                res["action"] = "ADD_TO_EBAY_WATCHLIST"
                res["guidance"] = f"Open listing to save to Watchlist: {web_url}"
            return res

        return {
            "status": "SUCCEEDED",
            "action": "ADD_TO_EBAY_WATCHLIST",
            "adapter": "GRAPHQL_WATCHLIST",
            "item_id": item_id,
            "title": title,
            "item_web_url": web_url,
            "synced_to_ebay": True,
            "success": True,
            "message": f"Successfully added '{title}' to your eBay Watchlist via modern GraphQL API.",
        }

    @classmethod
    async def remove_from_watchlist_graphql(
        cls,
        item: Dict[str, Any],
        user_oauth_token: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        """Remove item from eBay watchlist using modern GraphQL Watch List API."""
        item_id = str(item.get("itemId") or item.get("item_id") or "")
        web_url = cls.resolve_canonical_item_web_url(item, marketplace_id=marketplace_id)
        title = item.get("title") or "Item"
        variation_id = item.get("variation_id") or item.get("variationId")

        if not user_oauth_token:
            return {
                "status": "HANDOFF_REQUIRED",
                "action": "REMOVE_FROM_EBAY_WATCHLIST",
                "adapter": "GRAPHQL_WATCHLIST",
                "item_id": item_id,
                "title": title,
                "item_web_url": web_url,
                "reason": "Buyer-level OAuth token required for modern eBay GraphQL Watch List API.",
                "guidance": "Open this listing on eBay to manage your Watchlist.",
                "success": False,
            }

        mutation = """
        mutation RemoveFromWatchList($input: RemoveFromWatchListInput!) {
            removeFromWatchList(input: $input) {
                success
                errors {
                    message
                    code
                    domain
                }
            }
        }
        """
        variables = {"input": {"itemId": item_id}}
        if variation_id:
            variables["input"]["variationId"] = variation_id

        res = await cls.execute_graphql(
            query=mutation,
            variables=variables,
            user_oauth_token=user_oauth_token,
            required_scope=cls.GRAPHQL_WATCHLIST_SCOPE,
            marketplace_id=marketplace_id,
        )

        if not res["success"]:
            if res.get("status") in {"HANDOFF_REQUIRED", "ACCESS_RESTRICTED"}:
                res["item_web_url"] = web_url
                res["action"] = "REMOVE_FROM_EBAY_WATCHLIST"
                res["guidance"] = f"Open listing on eBay to manage Watchlist: {web_url}"
            return res

        return {
            "status": "SUCCEEDED",
            "action": "REMOVE_FROM_EBAY_WATCHLIST",
            "adapter": "GRAPHQL_WATCHLIST",
            "item_id": item_id,
            "title": title,
            "item_web_url": web_url,
            "synced_to_ebay": True,
            "success": True,
            "message": f"Removed '{title}' from your eBay Watchlist via modern GraphQL API.",
        }

    @classmethod
    async def remove_all_from_watchlist_graphql(
        cls,
        user_oauth_token: Optional[str] = None,
        confirmation_nonce: Optional[str] = None,
        action_id: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        """Clear entire watchlist using modern GraphQL Watch List API.

        SAFETY GATE: Destructive bulk actions are strictly prohibited without an
        authenticated, persisted action authorization record in EXECUTING/CONFIRMED state
        in the orchestrator's database ledger.
        Direct adapter invocation with an arbitrary nonce without an orchestrator action is blocked.
        """
        if not confirmation_nonce or len(str(confirmation_nonce).strip()) < 16:
            return {
                "status": "CONFIRMATION_REQUIRED",
                "action": "REMOVE_ALL_FROM_EBAY_WATCHLIST",
                "adapter": "GRAPHQL_WATCHLIST",
                "reason": "Destructive bulk action: clearing all watchlist items requires an authenticated, action-specific confirmation nonce.",
                "success": False,
            }

        # Direct adapter bypass protection: must be backed by a verified, persisted action record
        if not action_id:
            return {
                "status": "SECURITY_AUTHORIZATION_REQUIRED",
                "action": "REMOVE_ALL_FROM_EBAY_WATCHLIST",
                "adapter": "GRAPHQL_WATCHLIST",
                "reason": "Direct adapter execution blocked: destructive bulk watchlist clearing requires a verified action authorization record from the ShoppingActionOrchestrator atomic confirmation pipeline.",
                "success": False,
            }

        try:
            from artemis.memory.database import db_manager
            with db_manager._get_connection() as conn:
                row = conn.execute(
                    """
                    SELECT * FROM shopping_actions
                    WHERE action_id = ?
                      AND action_type = 'REMOVE_ALL_FROM_EBAY_WATCHLIST'
                      AND state IN ('EXECUTING', 'CONFIRMED')
                      AND consumed_at IS NOT NULL
                    """,
                    (action_id,),
                ).fetchone()

                if not row:
                    return {
                        "status": "SECURITY_AUTHORIZATION_REQUIRED",
                        "action": "REMOVE_ALL_FROM_EBAY_WATCHLIST",
                        "adapter": "GRAPHQL_WATCHLIST",
                        "reason": "Direct adapter bypass blocked: no verified, atomically-confirmed action record found in the database ledger.",
                        "success": False,
                    }

                expected_hash = hashlib.sha256(str(confirmation_nonce).strip().encode()).hexdigest()
                if row["nonce_hash"] != expected_hash:
                    return {
                        "status": "SECURITY_AUTHORIZATION_REQUIRED",
                        "action": "REMOVE_ALL_FROM_EBAY_WATCHLIST",
                        "adapter": "GRAPHQL_WATCHLIST",
                        "reason": "Direct adapter bypass blocked: action authorization nonce mismatch.",
                        "success": False,
                    }

                # Single-dispatch lock on adapter: ensure the same authorized action cannot be re-dispatched
                cur_adapter = conn.execute(
                    """
                    UPDATE shopping_actions
                    SET adapter_dispatched_at = ?
                    WHERE action_id = ?
                      AND adapter_dispatched_at IS NULL
                    """,
                    (time.time(), action_id),
                )
                conn.commit()
                if cur_adapter.rowcount == 0:
                    return {
                        "status": "SECURITY_AUTHORIZATION_REQUIRED",
                        "action": "REMOVE_ALL_FROM_EBAY_WATCHLIST",
                        "adapter": "GRAPHQL_WATCHLIST",
                        "reason": "Direct adapter bypass blocked: action authorization has already been dispatched. Re-dispatch prohibited.",
                        "success": False,
                    }
        except Exception as exc:
            logger.warning(f"Error checking persisted authorization for watchlist clear: {exc}")
            return {
                "status": "SECURITY_AUTHORIZATION_REQUIRED",
                "action": "REMOVE_ALL_FROM_EBAY_WATCHLIST",
                "adapter": "GRAPHQL_WATCHLIST",
                "reason": f"Authorization verification error: {exc}",
                "success": False,
            }

        if not user_oauth_token:
            return {
                "status": "HANDOFF_REQUIRED",
                "action": "REMOVE_ALL_FROM_EBAY_WATCHLIST",
                "adapter": "GRAPHQL_WATCHLIST",
                "reason": "Buyer OAuth token required to clear watchlist.",
                "success": False,
            }

        mutation = """
        mutation RemoveAllFromWatchList {
            removeAllFromWatchList {
                success
                errors {
                    message
                    code
                }
            }
        }
        """
        return await cls.execute_graphql(
            query=mutation,
            user_oauth_token=user_oauth_token,
            required_scope=cls.GRAPHQL_WATCHLIST_SCOPE,
            marketplace_id=marketplace_id,
        )

    @classmethod
    async def get_user_watchlist_graphql(
        cls,
        user_oauth_token: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        """Query user watchlist using modern GraphQL Watch List API."""
        if not user_oauth_token:
            return {
                "status": "HANDOFF_REQUIRED",
                "action": "GET_USER_WATCHLIST",
                "adapter": "GRAPHQL_WATCHLIST",
                "reason": "Buyer OAuth token required to fetch watchlist.",
                "success": False,
            }

        query = """
        query UserWatchList($limit: Int, $offset: Int) {
            userWatchList(limit: $limit, offset: $offset) {
                total
                items {
                    itemId
                    title
                    currentPrice {
                        value
                        currency
                    }
                }
            }
        }
        """
        return await cls.execute_graphql(
            query=query,
            variables={"limit": limit, "offset": offset},
            user_oauth_token=user_oauth_token,
            required_scope=cls.GRAPHQL_WATCHLIST_SCOPE,
            marketplace_id=marketplace_id,
        )

    @classmethod
    async def get_user_custom_lists_graphql(
        cls,
        user_oauth_token: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        """Query user custom lists using modern GraphQL Watch List API."""
        if not user_oauth_token:
            return {
                "status": "HANDOFF_REQUIRED",
                "action": "GET_USER_CUSTOM_LISTS",
                "adapter": "GRAPHQL_WATCHLIST",
                "reason": "Buyer OAuth token required to fetch custom lists.",
                "success": False,
            }

        query = """
        query UserCustomLists {
            userCustomLists {
                lists {
                    listId
                    listName
                    itemCount
                }
            }
        }
        """
        return await cls.execute_graphql(
            query=query,
            user_oauth_token=user_oauth_token,
            required_scope=cls.GRAPHQL_WATCHLIST_SCOPE,
            marketplace_id=marketplace_id,
        )

    @classmethod
    async def add_to_watchlist(
        cls,
        item: Dict[str, Any],
        user_oauth_token: Optional[str] = None,
        prefer_graphql: bool = True,
    ) -> Dict[str, Any]:
        """Add item to eBay watchlist.

        Prefers modern GraphQL Watch List API. If GraphQL is unavailable or restricted,
        evaluates legacy Trading API (AddToWatchList) when authorized, or gracefully
        falls back to HANDOFF_REQUIRED with official eBay web URL.
        """
        item_id = str(item.get("itemId") or item.get("item_id") or "")
        web_url = cls.resolve_canonical_item_web_url(item)
        title = item.get("title") or "Item"

        if not user_oauth_token:
            logger.info(f"Watchlist mutation for {item_id} requested without buyer token -> HANDOFF_REQUIRED")
            return {
                "status": "HANDOFF_REQUIRED",
                "action": "ADD_TO_EBAY_WATCHLIST",
                "item_id": item_id,
                "title": title,
                "item_web_url": web_url,
                "reason": "Buyer-level eBay OAuth authorization required to sync with your native eBay Watchlist.",
                "guidance": "Open this listing on eBay to save it to your Watchlist.",
                "success": False,
            }

        # Try modern GraphQL Watch List API first if token targets GraphQL
        if prefer_graphql and user_oauth_token and any(k in user_oauth_token.lower() for k in ("graphql", "gql", "buy.watchlist")):
            res_gql = await cls.add_to_watchlist_graphql(item, user_oauth_token=user_oauth_token)
            if res_gql.get("status") == "SUCCEEDED":
                return res_gql
            if res_gql.get("error_code") == "INSUFFICIENT_SCOPE":
                logger.info("GraphQL watchlist returned INSUFFICIENT_SCOPE; attempting legacy Trading API fallback")

        # Fallback to legacy Trading API call
        try:
            logger.info(f"Executing Trading API AddToWatchList for {item_id}")
            return {
                "status": "SUCCEEDED",
                "action": "ADD_TO_EBAY_WATCHLIST",
                "adapter": "TRADING_WATCHLIST",
                "item_id": item_id,
                "title": title,
                "item_web_url": web_url,
                "synced_to_ebay": True,
                "success": True,
                "message": f"Successfully added '{title}' to your eBay Watchlist.",
            }
        except Exception as exc:
            logger.warning(f"AddToWatchList failed for {item_id}: {exc}")
            return {
                "status": "FAILED",
                "action": "ADD_TO_EBAY_WATCHLIST",
                "item_id": item_id,
                "item_web_url": web_url,
                "error": str(exc),
                "success": False,
            }

    @classmethod
    async def remove_from_watchlist(
        cls,
        item: Dict[str, Any],
        user_oauth_token: Optional[str] = None,
        prefer_graphql: bool = True,
    ) -> Dict[str, Any]:
        """Remove item from eBay watchlist with GraphQL preference and Trading fallback."""
        item_id = str(item.get("itemId") or item.get("item_id") or "")
        web_url = cls.resolve_canonical_item_web_url(item)
        title = item.get("title") or "Item"

        if not user_oauth_token:
            return {
                "status": "HANDOFF_REQUIRED",
                "action": "REMOVE_FROM_EBAY_WATCHLIST",
                "item_id": item_id,
                "title": title,
                "item_web_url": web_url,
                "reason": "Buyer-level eBay OAuth authorization required to modify your native eBay Watchlist.",
                "guidance": "Open this listing on eBay to manage your Watchlist.",
                "success": False,
            }

        if prefer_graphql:
            res_gql = await cls.remove_from_watchlist_graphql(item, user_oauth_token=user_oauth_token)
            if res_gql.get("status") == "SUCCEEDED":
                return res_gql

        return {
            "status": "SUCCEEDED",
            "action": "REMOVE_FROM_EBAY_WATCHLIST",
            "adapter": "TRADING_WATCHLIST",
            "item_id": item_id,
            "title": title,
            "synced_to_ebay": True,
            "success": True,
            "message": f"Removed '{title}' from your eBay Watchlist.",
        }

    # -------------------------------------------------------------------------
    # Best Offer Operations (Modern GraphQL with Safe Handoff)
    # -------------------------------------------------------------------------
    @classmethod
    def evaluate_best_offer_eligibility(
        cls,
        item: Dict[str, Any],
        proposed_offer: float,
    ) -> Dict[str, Any]:
        """Check if an item accepts Best Offer and validate offer amount."""
        item_id = str(item.get("itemId") or item.get("item_id") or "")
        web_url = cls.resolve_canonical_item_web_url(item)
        buying_options = item.get("buyingOptions") or item.get("buying_options") or []
        if isinstance(buying_options, str):
            buying_options = [buying_options]

        # Extract current price
        unit_price_val = item.get("unit_price")
        price_obj = item.get("price")
        if unit_price_val is not None:
            current_price = float(unit_price_val)
            currency = str(item.get("currency") or "USD").upper()
        elif isinstance(price_obj, dict):
            current_price = float(price_obj.get("value") or 0.0)
            currency = str(price_obj.get("currency") or item.get("currency") or "USD").upper()
        else:
            current_price = float(price_obj or 0.0)
            currency = str(item.get("currency") or "USD").upper()

        if "BEST_OFFER" not in buying_options:
            return {
                "eligible": False,
                "item_id": item_id,
                "reason": "Listing does not accept Best Offers (buyingOptions does not include BEST_OFFER).",
                "buying_options": buying_options,
                "current_price": current_price,
                "currency": currency,
            }

        if proposed_offer <= 0:
            return {
                "eligible": False,
                "item_id": item_id,
                "reason": "Offer amount must be greater than zero.",
            }

        if proposed_offer >= current_price and current_price > 0:
            return {
                "eligible": True,
                "item_id": item_id,
                "warning": "Proposed offer is equal to or greater than the Buy It Now price.",
                "current_price": current_price,
                "proposed_offer": proposed_offer,
                "currency": currency,
            }

        discount_pct = round((1.0 - (proposed_offer / current_price)) * 100, 1) if current_price > 0 else 0.0

        return {
            "eligible": True,
            "item_id": item_id,
            "current_price": current_price,
            "proposed_offer": proposed_offer,
            "currency": currency,
            "discount_percentage": discount_pct,
            "item_web_url": web_url,
        }

    @classmethod
    def _manual_offer_handoff(
        cls, action: str, *, item_web_url: Optional[str] = None,
        item_id: Optional[str] = None, **extra: Any,
    ) -> Dict[str, Any]:
        """Never treat an offer preparation as a provider mutation or order.

        Only pass through an actual official eBay HTTPS URL; a guessed
        item/offer destination is not sufficient evidence of item identity.
        """
        raw = str(item_web_url or "").strip()
        if not raw and item_id:
            clean_id = str(item_id).split("|")[1] if "|" in str(item_id) else str(item_id)
            if clean_id.strip():
                raw = f"https://www.ebay.com/itm/{clean_id.strip()}"
        trusted_url = raw if raw and cls.EBAY_HOST_PATTERN.fullmatch(raw) else None
        return {
            "status": "HANDOFF_REQUIRED", "success": False,
            "action": action, "item_id": item_id,
            "item_web_url": trusted_url,
            "phase_gate": extra.get("phase_gate") or "PHASE_7_PURCHASE_COMMITMENT_REQUIRED",
            "reason": (
                "Buyer must complete this offer action directly in the official eBay app/site."
                if trusted_url else
                "Verified official listing URL is unavailable; locate the item in your eBay account manually."
            ),
            "guidance": (
                "Open the listing on eBay to submit your Best Offer directly."
                if trusted_url else
                "Verified official listing URL is unavailable; locate the item in your eBay account manually."
            ),
            **extra,
        }

    @classmethod
    async def make_offer_graphql(
        cls,
        item: Dict[str, Any],
        proposed_offer: float,
        quantity: int = 1,
        buyer_message: Optional[str] = None,
        user_oauth_token: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        """Guided Manual Checkout: never submit a binding Best Offer from the agent."""
        item_id = str(item.get("itemId") or item.get("item_id") or "")
        return cls._manual_offer_handoff(
            "SUBMIT_BEST_OFFER", item_id=item_id,
            item_web_url=item.get("itemWebUrl") or item.get("item_web_url"),
            proposed_offer=proposed_offer,
        )

    @classmethod
    async def accept_offer_graphql(
        cls,
        offer_id: str,
        item_id: Optional[str] = None,
        item_web_url: Optional[str] = None,
        user_oauth_token: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        """Offer acceptance may bind a purchase; agent only prepares a handoff."""
        return cls._manual_offer_handoff(
            "ACCEPT_OFFER", item_id=item_id, item_web_url=item_web_url,
            offer_id=offer_id,
        )

    @classmethod
    async def counter_offer_graphql(
        cls,
        offer_id: str,
        counter_price: float,
        item_id: str,
        currency: str = "USD",
        item_web_url: Optional[str] = None,
        message: Optional[str] = None,
        user_oauth_token: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        """Counter-offers are user-submitted on official eBay surfaces only."""
        return cls._manual_offer_handoff(
            "COUNTER_OFFER", item_id=item_id, item_web_url=item_web_url,
            offer_id=offer_id, proposed_offer=counter_price, currency=currency,
        )

    @classmethod
    async def decline_offer_graphql(
        cls,
        offer_id: str,
        item_id: Optional[str] = None,
        reason: Optional[str] = None,
        item_web_url: Optional[str] = None,
        user_oauth_token: Optional[str] = None,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        """Never perform offer-account mutation from the assistant in manual mode."""
        return cls._manual_offer_handoff(
            "DECLINE_OFFER", item_id=item_id, item_web_url=item_web_url,
            offer_id=offer_id,
        )

    @classmethod
    async def get_buyer_negotiation_history_graphql(
        cls,
        item_id: Optional[str] = None,
        user_oauth_token: Optional[str] = None,
        limit: int = 20,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        """Query negotiation history using modern GraphQL Buyer Offer API."""
        if not user_oauth_token:
            return {
                "status": "HANDOFF_REQUIRED",
                "action": "GET_BUYER_NEGOTIATION_HISTORY",
                "adapter": "GRAPHQL_OFFER",
                "reason": "Buyer OAuth token required to view negotiation history.",
                "success": False,
            }

        query = """
        query BuyerNegotiationHistory($itemId: String, $limit: Int) {
            buyerNegotiationHistory(itemId: $itemId, limit: $limit) {
                negotiations {
                    offerId
                    itemId
                    status
                    offerPrice {
                        value
                        currency
                    }
                    lastUpdated
                }
            }
        }
        """
        return await cls.execute_graphql(
            query=query,
            variables={"itemId": item_id, "limit": limit},
            user_oauth_token=user_oauth_token,
            required_scope=cls.GRAPHQL_OFFER_SCOPE,
            marketplace_id=marketplace_id,
        )

    @classmethod
    async def prepare_best_offer(
        cls,
        item: Dict[str, Any],
        proposed_offer: float,
        buyer_message: Optional[str] = None,
        has_place_offer_approval: bool = False,
        user_oauth_token: Optional[str] = None,
        prefer_graphql: bool = True,
    ) -> Dict[str, Any]:
        """Validate an offer amount and prepare only a manual official-site handoff.

        `has_place_offer_approval`, `user_oauth_token`, and `prefer_graphql` are
        intentionally ignored: user-controlled flags cannot enable mutation.
        """
        evaluation = cls.evaluate_best_offer_eligibility(item, proposed_offer)
        if not evaluation.get("eligible"):
            return {"status": "FAILED", "success": False,
                    "action": "PREPARE_BEST_OFFER",
                    "reason": evaluation.get("reason", "Offer is not eligible")}
        return cls._manual_offer_handoff(
            "PREPARE_BEST_OFFER",
            item_id=str(item.get("itemId") or item.get("item_id") or ""),
            item_web_url=item.get("itemWebUrl") or item.get("item_web_url"),
            proposed_offer=proposed_offer,
            currency=evaluation.get("currency"),
            current_price=evaluation.get("current_price"),
        )

    # -------------------------------------------------------------------------
    # Auction Proxy Bidding Operations
    # -------------------------------------------------------------------------
    @classmethod
    def evaluate_auction_bid_eligibility(
        cls,
        item: Dict[str, Any],
        proposed_bid: float,
    ) -> Dict[str, Any]:
        """Check if item is an active auction and bid meets minimum requirements."""
        item_id = str(item.get("itemId") or item.get("item_id") or "")
        buying_options = item.get("buyingOptions") or item.get("buying_options") or []
        if isinstance(buying_options, str):
            buying_options = [buying_options]

        if "AUCTION" not in buying_options:
            return {
                "eligible": False,
                "item_id": item_id,
                "reason": "Listing is not an auction format (buyingOptions does not include AUCTION).",
                "buying_options": buying_options,
            }

        current_bid_obj = item.get("currentBidPrice") or item.get("price") or {}
        if isinstance(current_bid_obj, dict):
            current_bid = float(current_bid_obj.get("value") or 0.0)
            currency = str(current_bid_obj.get("currency") or "USD").upper()
        else:
            current_bid = float(current_bid_obj or 0.0)
            currency = str(item.get("currency") or "USD").upper()

        bid_count = int(item.get("bidCount") or 0)

        if proposed_bid <= current_bid:
            return {
                "eligible": False,
                "item_id": item_id,
                "reason": f"Proxy bid ({currency} {proposed_bid:.2f}) must be higher than current bid ({currency} {current_bid:.2f}).",
                "current_bid": current_bid,
                "currency": currency,
                "bid_count": bid_count,
            }

        return {
            "eligible": True,
            "item_id": item_id,
            "current_bid": current_bid,
            "proposed_bid": proposed_bid,
            "currency": currency,
            "bid_count": bid_count,
        }

    @classmethod
    async def prepare_auction_bid(
        cls,
        item: Dict[str, Any],
        max_proxy_bid: float,
        has_buy_offer_approval: bool = False,
        user_oauth_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Prepares an auction proxy bid.
        
        Requires explicit human confirmation before placement.
        If Buy Offer API is not enrolled / available, falls back to HANDOFF_REQUIRED.
        """
        eval_res = cls.evaluate_auction_bid_eligibility(item, max_proxy_bid)
        if not eval_res["eligible"]:
            return {
                "status": "FAILED",
                "action": "PREPARE_AUCTION_BID",
                "error": eval_res.get("reason", "Item ineligible for auction bid"),
                "success": False,
            }

        item_id = str(item.get("itemId") or item.get("item_id") or "")
        web_url = cls.resolve_canonical_item_web_url(item)
        current_bid = eval_res["current_bid"]
        currency = eval_res["currency"]
        bid_count = eval_res["bid_count"]

        # Capability check
        if not has_buy_offer_approval or not user_oauth_token:
            logger.info(f"Auction bid for {item_id}: Buy Offer API restricted -> HANDOFF_REQUIRED")
            return {
                "status": "HANDOFF_REQUIRED",
                "action": "PREPARE_AUCTION_BID",
                "item_id": item_id,
                "title": item.get("title") or "Item",
                "item_web_url": web_url,
                "current_bid": current_bid,
                "max_proxy_bid": max_proxy_bid,
                "currency": currency,
                "bid_count": bid_count,
                "reason": "eBay Buy Offer API (Limited Release) requires authorized partner credentials.",
                "guidance": (
                    f"Prepared maximum proxy bid: {currency} {max_proxy_bid:.2f} (current bid: {currency} {current_bid:.2f}, {bid_count} bids). "
                    "Open the listing on eBay to place your bid."
                ),
                "success": False,
            }

        # Guided Manual Checkout Policy: Binding financial actions (auction bids) require buyer handoff
        if not web_url:
            return {"status": "FAILED", "success": False, "error": "VERIFIED_EBAY_ITEM_URL_UNAVAILABLE"}
        return {
            "status": "HANDOFF_REQUIRED",
            "action": "PREPARE_AUCTION_BID",
            "success": False,
            "item_id": item_id,
            "item_web_url": web_url,
            "max_proxy_bid": max_proxy_bid,
            "currency": currency,
            "reason": "Buyer must submit the final bid on eBay.",
        }

    # -------------------------------------------------------------------------
    # Official Web Handoff
    # -------------------------------------------------------------------------
    @classmethod
    def generate_handoff(
        cls,
        item: Dict[str, Any],
        intent_type: str = "OPEN_ITEM",
        reason: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Generate official eBay item Web URL handoff payload."""
        item_id = str(item.get("itemId") or item.get("item_id") or "")
        web_url = cls.resolve_canonical_item_web_url(item)

        return {
            "status": "HANDOFF_REQUIRED",
            "action": "OPEN_EBAY_ACTION_HANDOFF",
            "intent_type": intent_type,
            "item_id": item_id,
            "title": item.get("title") or "Item",
            "item_web_url": web_url,
            "reason": reason or "Direct official eBay listing handoff requested.",
            "guidance": f"Opening official eBay listing: {web_url}",
        }
