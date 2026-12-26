"""Stale Product Data Freshness, Missing Specification Fallback, and Selective Refresh Service.

Implements the selective data freshness policy (Blueprint Section 5 & Issue 3):
- Volatile data (Price, Availability, Deals, Stock status):
  Checked for freshness. If stale (e.g. > 15 mins) and the user asks about price/stock,
  the latest live price is retrieved from the Browse API and the cache is updated.
- Missing Specifications Fallback (Dynamic getItem):
  If the user asks technical attribute questions (processor, RAM, storage, GPU, display)
  and the basic search candidate lacks these specifications, dynamically calls
  Browse API getItem to hydrate detailed aspects into the cache. Never assumes guaranteed 0ms.
- Cached Verified Specifications:
  If the requested hardware specifications are already present and verified in the cache,
  reused without an unnecessary network roundtrip.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from artemis.core.logger import get_logger

logger = get_logger("product_freshness")

# Default staleness threshold for price & stock (15 minutes)
DEFAULT_PRICE_FRESHNESS_TTL_SECONDS: float = 15 * 60.0

# Specification categories and common aspect names
SPEC_KEYWORDS_MAP: Dict[str, List[str]] = {}  # Attribute names come from query text and item taxonomy.


class ProductFreshnessService:
    """Evaluates product data freshness and conditionally refreshes volatile or missing fields."""

    PRICE_AVAILABILITY_PATTERNS = [
        re.compile(r"\b(?:price|cost|how\s+much|current\s+price|in\s+stock|available|availability|discount|deal|cheaper|priciest)\b", re.IGNORECASE),
        re.compile(r"\b(?:has\s+the\s+price\s+changed|is\s+it\s+still\s+[$£€¥₹₩₽₪₫]?\s*\d+)\b", re.IGNORECASE),
        re.compile(r"\b(?:still\s+available|out\s+of\s+stock|buy\s+now\s+price)\b", re.IGNORECASE),
    ]

    STATIC_SPEC_PATTERNS = [
        re.compile(r"\b(?:compare|comparison|specification|specifications|specs|details|attributes|dimensions|material|capacity|compatibility|compatible|support)\b", re.IGNORECASE),
        re.compile(r"\b(?:what|which|how)\b.{0,80}\b(?:is|are|has|have|supports?|includes?)\b", re.IGNORECASE),
        re.compile(r"\b(?:does|do)\b.{0,60}\b(?:support|include|fit|work)\b", re.IGNORECASE),
    ]

    @classmethod
    def is_price_or_availability_query(cls, query: str) -> bool:
        """Return True if the user is asking about price, discounts, or stock status."""
        text = str(query or "").strip().lower()
        return any(p.search(text) for p in cls.PRICE_AVAILABILITY_PATTERNS)

    @classmethod
    def is_static_spec_query(cls, query: str) -> bool:
        """Return True if the user is asking about hardware specs or use-case compatibility."""
        text = str(query or "").strip().lower()
        return any(p.search(text) for p in cls.STATIC_SPEC_PATTERNS)

    @classmethod
    def detect_queried_spec_types(cls, query: str) -> List[str]:
        """Return explicit attribute terms; category aspect names are discovered separately."""
        text = str(query or "").strip().casefold()
        terms = set(re.findall(r"[\w-]+", text))
        ignored = {
            "what", "which", "does", "have", "has", "with", "that", "this", "good", "better", "best",
            "more", "less", "than", "compare", "between", "the", "for", "and", "are", "its", "item",
            "product", "option", "one", "two", "first", "second", "third", "can", "could", "will",
            "would", "support", "supports", "supported", "supporting", "take", "takes", "fit", "fits",
            "handle", "handles", "run", "runs", "upgrade", "upgrades", "upgradable", "upgradeable"
        }
        filtered = []
        for term in terms:
            if len(term) <= 2 or term in ignored:
                continue
            if re.match(r"^\d+(?:gb|tb|mb|ghz|mhz|in|inch|mm|cm|kg|lb|lbs|v|w)?$", term):
                continue
            filtered.append(term)
        return sorted(filtered)

    @classmethod
    def extract_existing_aspect_keys(cls, item: Dict[str, Any]) -> Set[str]:
        """Extract all known aspect names present in the item payload."""
        keys: Set[str] = set()

        # Check dictionary aspects
        aspects = item.get("aspects") or item.get("specifications") or {}
        if isinstance(aspects, dict):
            for k in aspects.keys():
                keys.add(str(k).strip().lower())

        # Check eBay localizedAspects list
        loc_aspects = item.get("localizedAspects") or []
        if isinstance(loc_aspects, list):
            for a in loc_aspects:
                if isinstance(a, dict) and a.get("name"):
                    keys.add(str(a["name"]).strip().lower())

        return keys

    @classmethod
    def find_missing_specs(
        cls,
        item: Dict[str, Any],
        queried_spec_types: List[str],
        category_id: Optional[str] = None,
    ) -> List[str]:
        """Determine which of the queried specification types are absent from the item using category taxonomy awareness."""
        existing_aspects = cls.extract_existing_aspect_keys(item)
        missing: List[str] = []

        for spec_type in queried_spec_types:
            aliases = SPEC_KEYWORDS_MAP.get(spec_type, [spec_type])
            found = any(any(alias in existing for existing in existing_aspects) for alias in aliases)
            if not found:
                missing.append(spec_type)

        # Dynamic category taxonomy aspect inspection if category_id provided
        if category_id:
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                cat_aspects = AspectDiscovery.get_aspect_names_sync(category_id)
                for ca in cat_aspects:
                    ca_low = ca.lower()
                    for st in queried_spec_types:
                        if st in ca_low and not any(ca_low in ex for ex in existing_aspects):
                            if ca not in missing and st not in missing:
                                missing.append(ca)
            except Exception:
                pass

        return missing

    @classmethod
    def is_price_stale(
        cls,
        item: Dict[str, Any],
        max_age_seconds: float = DEFAULT_PRICE_FRESHNESS_TTL_SECONDS,
        current_time: Optional[float] = None,
    ) -> bool:
        """Check whether price and availability data has exceeded the staleness threshold."""
        now = current_time if current_time is not None else time.time()
        last_checked = (
            item.get("price_checked_at")
            or item.get("last_verified_at")
            or item.get("cached_at")
        )
        if last_checked is None:
            return True

        if isinstance(last_checked, str):
            try:
                from datetime import datetime
                dt = datetime.fromisoformat(last_checked)
                last_checked_ts = dt.timestamp()
            except Exception:
                return True
        else:
            try:
                last_checked_ts = float(last_checked)
            except Exception:
                return True

        age = now - last_checked_ts
        return age >= float(max_age_seconds)

    @classmethod
    async def evaluate_and_refresh(
        cls,
        item: Dict[str, Any],
        query: str,
        max_age_seconds: float = DEFAULT_PRICE_FRESHNESS_TTL_SECONDS,
        client: Optional[Any] = None,
    ) -> Tuple[Dict[str, Any], bool, str]:
        """Check freshness against query intent and refresh if volatile fields are stale,

        or if requested technical specifications are missing from the cached item.

        Returns:
            Tuple of (item_dict, was_refreshed: bool, explanation: str)
        """
        item_id = item.get("itemId") or item.get("item_id")
        cat_id = item.get("categoryId") or item.get("category_id")
        needs_price_check = cls.is_price_or_availability_query(query)
        is_spec_query = cls.is_static_spec_query(query)

        # ---------------------------------------------------------------------
        # Case 1: Hardware Specifications Query (Missing Specification Fallback)
        # ---------------------------------------------------------------------
        if is_spec_query and not needs_price_check:
            queried_specs = cls.detect_queried_spec_types(query)
            missing = cls.find_missing_specs(item, queried_specs, category_id=cat_id)

            if not missing:
                # Verified cache hit: specs already present
                return item, False, "Reused cached product specifications (verified cache hit)"

            # Specifications are missing: must dynamically fetch full item details via getItem
            if not item_id:
                return item, False, "Specifications missing but cannot refresh: missing item ID"

            try:
                import inspect
                from unittest.mock import AsyncMock
                from artemis.ebay.client import ebay_client
                cli = client or ebay_client
                leg_fn = getattr(cli, "get_item_by_legacy_id", None)
                is_real_coro = inspect.iscoroutinefunction(leg_fn) or isinstance(leg_fn, AsyncMock)
                if str(item_id).strip().isdigit() and callable(leg_fn) and is_real_coro:
                    detailed = await leg_fn(str(item_id).strip())
                else:
                    detailed = await cli.get_item(item_id, refresh=True)
                if detailed:
                    updated_item = dict(item)
                    loc_aspects = detailed.get("localizedAspects", [])
                    updated_item["localizedAspects"] = loc_aspects
                    aspects_dict = {}
                    for a in loc_aspects:
                        if isinstance(a, dict) and a.get("name") and a.get("value"):
                            aspects_dict[a["name"]] = a["value"]
                    updated_item["aspects"] = aspects_dict
                    updated_item["description"] = detailed.get("description", "")
                    updated_item["shortDescription"] = detailed.get("shortDescription", "")
                    updated_item["item_details_fetched"] = True
                    updated_item["spec_hydrated_at"] = time.time()
                    logger.info(f"Dynamically hydrated {len(loc_aspects)} aspects for item {item_id} (Missing: {missing})")
                    return updated_item, True, f"Hydrated missing specifications ({', '.join(missing)}) via eBay Browse getItem API"
            except Exception as e:
                logger.warning(f"Dynamic specification hydration failed for {item_id}: {e}")
                return item, False, f"Specification hydration attempted but failed: {e}"

        # ---------------------------------------------------------------------
        # Case 2: Price or Availability Stale Refresh
        # ---------------------------------------------------------------------
        is_stale = cls.is_price_stale(item, max_age_seconds)

        if needs_price_check and is_stale:
            if not item_id:
                return item, False, "Cannot refresh: missing item ID"

            try:
                import inspect
                from unittest.mock import AsyncMock
                from artemis.ebay.client import ebay_client
                cli = client or ebay_client
                leg_fn = getattr(cli, "get_item_by_legacy_id", None)
                is_real_coro = inspect.iscoroutinefunction(leg_fn) or isinstance(leg_fn, AsyncMock)
                if str(item_id).strip().isdigit() and callable(leg_fn) and is_real_coro:
                    fresh_details = await leg_fn(str(item_id).strip())
                else:
                    fresh_details = await cli.get_item(item_id, refresh=True)
                if fresh_details:
                    updated_item = dict(item)
                    fresh_price = fresh_details.get("price", {})
                    if fresh_price:
                        updated_item["price"] = fresh_price
                        updated_item["base_price"] = float(fresh_price.get("value", 0.0))
                        updated_item["currency"] = fresh_price.get("currency") or item.get("currency") or "USD"
                    updated_item["estimatedAvailabilities"] = fresh_details.get("estimatedAvailabilities", [])
                    updated_item["price_checked_at"] = time.time()
                    logger.info(f"Refreshed live price/stock for item {item_id}: {fresh_price}")
                    return updated_item, True, "Refreshed latest live price and availability from eBay Browse API"
            except Exception as e:
                logger.warning(f"Live price refresh failed for {item_id}: {e}")
                return item, False, f"Price refresh attempted but failed: {e}"

        # ---------------------------------------------------------------------
        # Case 3: Fresh Cache Hit
        # ---------------------------------------------------------------------
        return item, False, "Cached data is fresh; reused without API roundtrip"
