"""One context-scoped Browse transport. Failures never produce listing evidence."""
from collections import OrderedDict
from copy import deepcopy
from enum import Enum
import json
import time
from typing import Any
from urllib.parse import urlencode

import httpx
from pydantic import Field

from artemis.core.config import settings
from artemis.ebay.auth import ebay_auth
from backend.domain.contracts import Contract


class RetrievalStatus(str, Enum):
    SUCCESS = "SUCCESS"
    EMPTY = "EMPTY"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    ERROR = "ERROR"


class BrowseContext(Contract):
    environment: str
    marketplace: str
    locale: str | None = None
    destination: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def configured(cls, constraints=None):
        values = constraints or {}
        return cls(environment=settings.EBAY_ENVIRONMENT,
                   marketplace=values.get("marketplace") or settings.EBAY_MARKETPLACE_ID,
                   locale=values.get("locale"), destination=values.get("destination") or {})

    @property
    def base_url(self):
        if self.environment not in {"production", "sandbox"}:
            raise ValueError("Unsupported eBay environment")
        host = "api.sandbox.ebay.com" if self.environment == "sandbox" else "api.ebay.com"
        return f"https://{host}/buy/browse/v1"


class RetrievalOutcome(Contract):
    status: RetrievalStatus
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    http_status: int | None = None
    cached: bool = False

    @property
    def succeeded(self):
        return self.status in {RetrievalStatus.SUCCESS, RetrievalStatus.EMPTY, RetrievalStatus.PARTIAL}


class BrowseTransport:
    # Context, operation, identifiers and fieldgroups all participate in the key.
    # Only successful GETs are cached. Refresh bypasses volatile listing data.
    _cache = OrderedDict()
    cache_limit = 256
    cache_ttl = 30.0

    @classmethod
    async def request(cls, method, path, *, context=None, params=None, payload=None,
                      refresh=False, token=None):
        context = context or BrowseContext.configured()
        method = method.upper()
        if not path.startswith("/") or ".." in path or "://" in path:
            raise ValueError("Browse operation must be a relative API path")
        url = context.base_url + path
        key = json.dumps([context.model_dump(), method, path, params, payload], sort_keys=True)
        now = time.monotonic()
        if method == "GET" and not refresh and key in cls._cache:
            expires, outcome = cls._cache[key]
            if expires > now:
                cls._cache.move_to_end(key)
                return outcome.model_copy(update={"cached": True}, deep=True)
            del cls._cache[key]
        try:
            token = token or await ebay_auth.get_application_token(environment=context.environment)
        except Exception:
            return RetrievalOutcome(status=RetrievalStatus.UNAVAILABLE, error="Application authentication unavailable")
        if not token:
            return RetrievalOutcome(status=RetrievalStatus.UNAVAILABLE, error="Application token unavailable")
        headers = {"Authorization": f"Bearer {token}",
                   "X-EBAY-C-MARKETPLACE-ID": context.marketplace,
                   "Content-Type": "application/json"}
        if context.locale:
            headers["Accept-Language"] = context.locale
        destination = context.destination
        location = []
        if destination.get("country"):
            location.append(("country", destination["country"]))
        if destination.get("postal_code"):
            location.append(("zip", destination["postal_code"]))
        if location:
            headers["X-EBAY-C-ENDUSERCTX"] = "contextualLocation=" + urlencode(location, safe="").replace("&", ",")
        # At most one retry for idempotent GETs. A rejected cached credential
        # is refreshed once; consequential POSTs are never replayed.
        attempts = 2 if method == "GET" else 1
        async with httpx.AsyncClient(timeout=10.0) as client:
            for attempt in range(attempts):
                try:
                    response = await client.request(method, url, headers=headers, params=params, json=payload)
                    if response.status_code == 401 and attempt + 1 < attempts:
                        ebay_auth.invalidate_application_token(token, context.environment)
                        try:
                            refreshed = await ebay_auth.get_application_token(environment=context.environment)
                        except Exception:
                            refreshed = None
                        if not refreshed or refreshed == token:
                            return RetrievalOutcome(status=RetrievalStatus.UNAVAILABLE,
                                                    error="Application authentication unavailable", http_status=401)
                        token = refreshed
                        headers["Authorization"] = f"Bearer {token}"
                        continue
                    if response.status_code in {429, 502, 503, 504} and attempt + 1 < attempts:
                        continue
                    if not 200 <= response.status_code < 300:
                        try:
                            error_data = response.json()
                        except ValueError:
                            error_data = {}
                        if not isinstance(error_data, dict):
                            error_data = {}
                        return RetrievalOutcome(status=RetrievalStatus.ERROR,
                                                data=error_data, error=f"Browse HTTP {response.status_code}", http_status=response.status_code)
                    data = response.json()
                    if not isinstance(data, dict):
                        raise ValueError("Browse response must be an object")
                    if data.get("errors"):
                        return RetrievalOutcome(status=RetrievalStatus.ERROR, data=data,
                                                error="Browse rejected the request", http_status=response.status_code)
                    if any(not isinstance(data[k], list) or any(not isinstance(item, dict) for item in data[k])
                           for k in ("itemSummaries", "items") if k in data):
                        raise ValueError("Browse item collection is malformed")
                    collections = [data[k] for k in ("itemSummaries", "items") if k in data]
                    status = (RetrievalStatus.PARTIAL if data.get("warnings") else
                              RetrievalStatus.EMPTY if collections and not any(collections) else RetrievalStatus.SUCCESS)
                    outcome = RetrievalOutcome(status=status, data=data, http_status=response.status_code)
                    if method == "GET" and status != RetrievalStatus.PARTIAL:
                        cls._cache[key] = (time.monotonic() + cls.cache_ttl, outcome.model_copy(deep=True))
                        cls._cache.move_to_end(key)
                        while len(cls._cache) > cls.cache_limit:
                            cls._cache.popitem(last=False)
                    return outcome
                except httpx.TransportError:
                    if attempt + 1 == attempts:
                        return RetrievalOutcome(status=RetrievalStatus.ERROR, error="Browse transport failed")
                except (ValueError, TypeError):
                    return RetrievalOutcome(status=RetrievalStatus.ERROR, error="Malformed Browse response")


def search_result(outcome, params, elapsed_ms, refinements):
    """Compatibility view; preserve pagination and failure/empty distinctions."""
    data = outcome.data if outcome.succeeded else {}
    items = deepcopy(data.get("itemSummaries") or [])
    return {"items": items, "total": data.get("total", len(items)),
            "next": data.get("next"), "offset": data.get("offset"), "limit": data.get("limit"),
            "warnings": data.get("warnings", []), "errors": outcome.data.get("errors", []),
            "retrieval_status": outcome.status.value, "api_error": outcome.error,
            "api_status": outcome.http_status, "is_live_api": outcome.succeeded,
            "cached": outcome.cached, "raw_count": len(items), "params": params,
            "latency_ms": elapsed_ms, "refinements": refinements}
