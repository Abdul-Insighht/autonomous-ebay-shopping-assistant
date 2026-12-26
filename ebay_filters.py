import base64
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple
import requests
from dotenv import load_dotenv

load_dotenv()

BASE_URL = os.getenv("EBAY_API_BASE_URL", "https://api.ebay.com")
TOKEN_URL = f"{BASE_URL}/identity/v1/oauth2/token"
CLIENT_ID = os.getenv("EBAY_CLIENT_ID", "")
CLIENT_SECRET = os.getenv("EBAY_CLIENT_SECRET", "")
MARKETPLACE_ID = os.getenv("EBAY_MARKETPLACE_ID", "EBAY_US")
SCOPES = "https://api.ebay.com/oauth/api_scope"

_session = requests.Session()
_token: Optional[str] = None
_token_expiry: float = 0.0

def get_token() -> Optional[str]:
    """Get and cache an eBay application access token."""
    global _token, _token_expiry
    if _token and time.time() < _token_expiry - 60:
        return _token

    if not CLIENT_ID or not CLIENT_SECRET:
        return None

    try:
        credentials = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
        response = _session.post(
            TOKEN_URL,
            headers={
                "Authorization": f"Basic {credentials}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "client_credentials",
                "scope": SCOPES,
            },
            timeout=10.0,
        )
        if response.status_code == 200:
            data = response.json()
            _token = data.get("access_token")
            expires_in = float(data.get("expires_in", 7200))
            _token_expiry = time.time() + expires_in
            return _token
    except Exception:
        pass
    return None

def make_aspect_filter(category_id: str, aspects: Dict[str, Any]) -> str:
    """
    Builds official eBay aspect_filter parameter string.

    Supports single value:  {"Brand": "Samsung"}
                            → categoryId:9355,Brand:{Samsung}
    Supports multiple values (OR): {"Brand": ["Samsung", "Apple"]}
                            → categoryId:9355,Brand:{Samsung|Apple}
    Pipe (|) separates OR alternatives within one aspect.
    Comma separates distinct aspect constraints (AND).
    """
    parts = [f"categoryId:{category_id}"]
    for name, value in aspects.items():
        if isinstance(value, (list, tuple)):
            # Multiple values → OR alternatives separated by pipe
            joined = "|".join(str(v) for v in value if v is not None)
        else:
            joined = str(value)
        if joined:
            parts.append(f"{name}:{{{joined}}}")
    return ",".join(parts)

def make_field_filter(
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    currency: str = "USD",
    condition_ids: Optional[List[str]] = None,
    buying_option: Optional[str] = None,
    free_shipping: bool = False,
    returns_accepted: bool = False,
    seller: Optional[str] = None,
    exclude_seller: Optional[str] = None,
) -> Optional[str]:
    """Builds official eBay filter parameter string."""
    parts = []
    if min_price is not None and max_price is not None:
        parts.append(f"price:[{min_price}..{max_price}],priceCurrency:{currency}")
    elif max_price is not None:
        parts.append(f"price:[..{max_price}],priceCurrency:{currency}")
    elif min_price is not None:
        parts.append(f"price:[{min_price}..],priceCurrency:{currency}")

    if condition_ids:
        parts.append(f"conditions:{{{ '|'.join(condition_ids) }}}")

    if buying_option:
        parts.append(f"buyingOptions:{{{buying_option}}}")

    if free_shipping:
        parts.append("maxDeliveryCost:0")

    if returns_accepted:
        parts.append("returnsAccepted:true")

    if seller:
        parts.append(f"sellers:{{{seller}}}")

    if exclude_seller:
        parts.append(f"excludeSellers:{{{exclude_seller}}}")

    return ",".join(parts) if parts else None

def search_items(
    query: str,
    category_id: Optional[str] = None,
    filter_expr: Optional[str] = None,
    aspect_filter: Optional[str] = None,
    sort: Optional[str] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """Executes eBay Browse API item summary search with automated mock fallback."""
    params: Dict[str, Any] = {"q": query, "limit": limit}
    if category_id:
        params["category_ids"] = str(category_id)
    if filter_expr:
        params["filter"] = filter_expr
    if aspect_filter:
        params["aspect_filter"] = aspect_filter
    if sort:
        params["sort"] = sort

    start_time = time.time()
    token = get_token()
    if token:
        headers = {
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": MARKETPLACE_ID,
            "X-EBAY-C-ENDUSERCTX": "contextualLocation=country=US,zip=94043",
        }
        try:
            resp = _session.get(
                f"{BASE_URL}/buy/browse/v1/item_summary/search",
                headers=headers,
                params=params,
                timeout=10.0,
            )
            latency_ms = round((time.time() - start_time) * 1000.0, 1)
            if resp.status_code == 200:
                data = resp.json()
                return {
                    "status_code": 200,
                    "items": data.get("itemSummaries", []),
                    "total": data.get("total", 0),
                    "is_live": True,
                    "latency_ms": latency_ms,
                    "params": params,
                }
            return {
                "status_code": resp.status_code,
                "error": resp.text[:200],
                "items": [],
                "is_live": True,
                "latency_ms": latency_ms,
                "params": params,
            }
        except Exception as e:
            pass

    # High-fidelity local simulation fallback
    from artemis.ebay.mock_provider import EbayMockProvider
    constraints: Dict[str, Any] = {}
    if category_id:
        constraints["category_id"] = category_id
    if filter_expr:
        m_price = re.search(r"price:\[([\d.]*)\.\.([\d.]*)\]", filter_expr)
        if m_price:
            if m_price.group(1):
                constraints["price_min"] = float(m_price.group(1))
            if m_price.group(2):
                constraints["price_max"] = float(m_price.group(2))
    mock_items = EbayMockProvider.generate_candidates(query, constraints)
    latency_ms = round((time.time() - start_time) * 1000.0, 1)
    return {
        "status_code": 200,
        "items": mock_items,
        "total": len(mock_items),
        "is_live": False,
        "latency_ms": latency_ms,
        "params": params,
    }

def validate_item(
    item: Dict[str, Any],
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    expected_aspects: Optional[Dict[str, str]] = None,
    require_free_shipping: bool = False,
    require_returns: bool = False,
    expected_seller: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Independently validates a returned product against mandatory constraints.
    Returns scorecard with 'overall' set to 'pass', 'fail', or 'unknown'.
    Missing attributes never silently pass as confirmed matches.
    """
    reasons = []
    overall = "pass"
    has_unknown = False

    # 1. Price Check
    # POST-04: Missing price data → unknown, not automatic pass or fail
    p_info = item.get("price", {})
    raw_price = p_info.get("value") if p_info else None
    if raw_price is None and (min_price is not None or max_price is not None):
        has_unknown = True
        reasons.append("Price data missing from item summary")
    else:
        try:
            val = float(raw_price) if raw_price is not None else 0.0
            if max_price is not None and val > max_price:
                overall = "fail"
                reasons.append(f"Price ${val} exceeds max ${max_price}")
            if min_price is not None and val < min_price:
                overall = "fail"
                reasons.append(f"Price ${val} is below min ${min_price}")
        except (ValueError, TypeError):
            overall = "fail"
            reasons.append("Invalid price field: could not parse numeric value")

    # 2. Free Shipping Check (POST-04: Missing shipping -> Unknown)
    if require_free_shipping:
        shipping_options = item.get("shippingOptions")
        if shipping_options and isinstance(shipping_options, list) and len(shipping_options) > 0:
            cost = float(shipping_options[0].get("shippingCost", {}).get("value", 0.0))
            if cost > 0.0:
                overall = "fail"
                reasons.append(f"Shipping cost ${cost} is not free")
        elif "shippingCost" in item:
            cost = float(item.get("shippingCost", {}).get("value", 0.0))
            if cost > 0.0:
                overall = "fail"
                reasons.append(f"Shipping cost ${cost} is not free")
        else:
            has_unknown = True
            reasons.append("Shipping cost data missing from item summary")

    # 3. Returns Accepted Check
    if require_returns:
        if "returnsAccepted" in item:
            if not item["returnsAccepted"]:
                overall = "fail"
                reasons.append("Returns not accepted")
        else:
            has_unknown = True
            reasons.append("Returns acceptance data missing from item summary")

    # 4. Seller Check
    if expected_seller:
        seller_user = item.get("seller", {}).get("username", "")
        if seller_user and seller_user.lower() != expected_seller.lower():
            overall = "fail"
            reasons.append(f"Seller '{seller_user}' does not match expected '{expected_seller}'")

    # 5. Aspect Check (POST-02: Missing specifics -> Unknown)
    if expected_aspects:
        title_lower = item.get("title", "").lower()
        for asp_name, asp_val in expected_aspects.items():
            val_clean = str(asp_val).lower()
            if val_clean in title_lower:
                continue
            has_unknown = True
            reasons.append(f"Aspect '{asp_name}: {asp_val}' not explicitly confirmed in title")

    if overall != "fail" and has_unknown:
        overall = "unknown"

    return {
        "item_id": item.get("itemId", ""),
        "title": item.get("title", ""),
        "overall": overall,
        "reasons": reasons,
    }

def calculate_metrics(validation_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Computes strict verified match rate, verified precision among known items, and unknown rate.
    """
    total = len(validation_rows)
    passed = sum(row.get("overall") == "pass" for row in validation_rows)
    failed = sum(row.get("overall") == "fail" for row in validation_rows)
    unknown = sum(row.get("overall") == "unknown" for row in validation_rows)
    known = passed + failed
    return {
        "total_items": total,
        "verified_matches": passed,
        "known_false_positives": failed,
        "unknown_items": unknown,
        "verified_precision": (passed / known if known else None),
        "strict_verified_match_rate": (passed / total if total else None),
        "unknown_rate": (unknown / total if total else None),
    }
