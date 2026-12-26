"""Normalization helpers for marketplace product context.

The blueprint requires that raw Browse API payloads are not persisted. These
helpers reduce an eBay listing (or an already-normalized card) to the small set
of fields the assistant actually uses. Missing facts stay missing: no seller
rating, shipping cost or condition is invented.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


def _first(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    return value


def _float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        text = str(value).replace(",", "").strip()
        if not text:
            return None
        return float(text)
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> Optional[int]:
    number = _float(value)
    return int(number) if number is not None else None


def _price_parts(item: Dict[str, Any]) -> tuple[Optional[float], Optional[str]]:
    price = item.get("price")
    if isinstance(price, dict):
        return _float(price.get("value")), price.get("currency") or item.get("currency")
    if isinstance(price, (int, float)):
        return float(price), item.get("currency")
    return _float(item.get("price_amount") or item.get("base_price")), item.get("currency")


def _shipping_cost(item: Dict[str, Any]) -> Optional[float]:
    for key in ("shipping_cost", "shippingCost"):
        if key in item:
            value = item.get(key)
            if isinstance(value, dict):
                return _float(value.get("value"))
            return _float(value)
    options = item.get("shippingOptions") or []
    if isinstance(options, list) and options:
        first = options[0] or {}
        cost = first.get("shippingCost")
        if isinstance(cost, dict):
            return _float(cost.get("value"))
        return _float(cost)
    return None


def _seller(item: Dict[str, Any]) -> Dict[str, Any]:
    seller = item.get("seller") if isinstance(item.get("seller"), dict) else {}
    username = item.get("seller_username") or seller.get("username")
    score = item.get("seller_feedback_score")
    if score is None:
        score = seller.get("feedbackScore")
    percentage = item.get("seller_feedback_percentage")
    if percentage is None:
        percentage = seller.get("feedbackPercentage")
    return {
        "seller_username": username,
        "seller_feedback_score": _int(score),
        "seller_feedback_percentage": _float(percentage),
    }


def normalize_product(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return a small normalized product record, or ``None`` without an item ID.

    A local snapshot ID is not an eBay item ID and must never be substituted for
    one (blueprint section 5 and section 8).
    """
    if not isinstance(item, dict):
        return None
    item_id = item.get("item_id") or item.get("ebay_item_id") or item.get("itemId")
    if not item_id:
        return None
    price, currency = _price_parts(item)
    seller = _seller(item)
    image = item.get("image")
    image_url = item.get("image_url") or (image.get("imageUrl") if isinstance(image, dict) else image)
    return {
        "ebay_item_id": str(item_id),
        "title": item.get("title"),
        "item_url": item.get("item_url") or item.get("itemWebUrl") or item.get("itemAffiliateWebUrl"),
        "image_url": image_url,
        "price_amount": price,
        "currency": currency,
        "condition_name": item.get("condition_name") or item.get("condition"),
        "shipping_cost": _shipping_cost(item),
        "seller_username": seller["seller_username"],
        "seller_feedback_score": seller["seller_feedback_score"],
        "seller_feedback_percentage": seller["seller_feedback_percentage"],
        "category_id": item.get("category_id") or item.get("categoryId"),
    }


def product_summary(item: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize an item for the LLM context (no raw marketplace payload)."""
    normalized = normalize_product(item) or {}
    summary = {
        "item_id": normalized.get("ebay_item_id") or item.get("item_id") or item.get("itemId"),
        "title": normalized.get("title") or item.get("title"),
        "price": normalized.get("price_amount"),
        "currency": normalized.get("currency"),
        "condition": normalized.get("condition_name"),
        "seller": normalized.get("seller_username"),
        "category_id": normalized.get("category_id"),
        "item_url": normalized.get("item_url"),
    }
    if normalized.get("shipping_cost") is not None:
        summary["shipping_cost"] = normalized["shipping_cost"]
    return summary


def item_id_of(item: Any) -> Optional[str]:
    """Extract an eBay item ID without falling back to local snapshot IDs."""
    if not isinstance(item, dict):
        return None
    value = item.get("item_id") or item.get("ebay_item_id") or item.get("itemId")
    return str(value) if value else None


def normalize_item_details(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return a bounded, normalized item-detail snapshot for the short TTL cache.

    Only fields used by follow-up questions are kept. Unknown or raw marketplace
    containers are not copied, so the cache never becomes a second raw payload
    store.
    """
    summary = product_summary(item)
    if not summary.get("item_id"):
        return None
    details = dict(summary)
    for key in (
        "brand", "model", "mpn", "color", "size", "aspects",
        "localizedAspects", "returnTerms", "shippingOptions",
        "shortDescription", "categoryPath", "categories",
        "cached_at", "last_verified_at", "_evidence_source", "_verified_at",
    ):
        if key in item and item[key] is not None:
            details[key] = item[key]
    return details


# Keys that commonly hold the complete raw listing or a nested product object.
_PAYLOAD_KEYS = {
    "items",
    "cached_items",
    "products",
    "product_data",
    "raw",
    "raw_item",
    "item",
    "sample_items",
    "examples",
    "listings",
    "results",
    "matches",
    "top_item",
    "candidates",
}


def _minimize_value(value: Any, depth: int = 0) -> Any:
    """Reduce an evidence value to scalars, counts and item references."""
    if depth > 4:
        return None
    if isinstance(value, dict):
        if item_id_of(value):
            return {
                "item_id": item_id_of(value),
                "title": value.get("title"),
                "price": value.get("price") if not isinstance(value.get("price"), dict) else value.get("price", {}).get("value"),
                "condition": value.get("condition") or value.get("condition_name"),
            }
        result: Dict[str, Any] = {}
        for key, nested in value.items():
            lowered = str(key).lower()
            if lowered in _PAYLOAD_KEYS:
                if isinstance(nested, list):
                    result[f"{key}_count"] = len(nested)
                    ids = [item_id_of(entry) for entry in nested]
                    result[f"{key}_item_ids"] = [i for i in ids if i][:25]
                continue
            minimized = _minimize_value(nested, depth + 1)
            if minimized is not None:
                result[key] = minimized
        return result
    if isinstance(value, (list, tuple)):
        ids = [item_id_of(entry) for entry in value]
        if any(ids):
            return {"count": len(value), "item_ids": [i for i in ids if i][:25]}
        return [_minimize_value(entry, depth + 1) for entry in value[:25]]
    if isinstance(value, str):
        # Never let an embedded raw payload string slip into evidence.
        return value if len(value) <= 500 else value[:500]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:500]


def minimize_search_evidence(
    category_clusters: Any = None,
    aspect_distributions: Any = None,
    popular_brands: Any = None,
    price_histogram: Any = None,
    deals: Any = None,
    cached_items: Any = None,
) -> Dict[str, Any]:
    """Return the minimized evidence payload persisted by the blueprint layer.

    Complete listing objects and repeated cached product JSON are replaced with
    item IDs and counts. The original raw Browse response is never stored here.
    """
    items = cached_items if isinstance(cached_items, list) else []
    item_ids = [item_id_of(entry) for entry in items]
    return {
        "category_clusters": _minimize_value(category_clusters) if category_clusters is not None else [],
        "aspect_distributions": _minimize_value(aspect_distributions) if aspect_distributions is not None else {},
        "popular_brands": _minimize_value(popular_brands) if popular_brands is not None else [],
        "price_histogram": _minimize_value(price_histogram) if price_histogram is not None else {},
        "deals": _minimize_value(deals) if deals is not None else {},
        "cached_items": {
            "count": len(items),
            "item_ids": [i for i in item_ids if i][:50],
        },
    }
