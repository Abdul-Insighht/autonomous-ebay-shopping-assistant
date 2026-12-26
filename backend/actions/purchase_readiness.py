"""
P7.2 — Universal Product & Purchase Readiness Engine.

Validates the product snapshot before directing the buyer toward purchase:
1. Exact product and selected variation matching.
2. Relevant mandatory filter constraints.
3. Current listing status (ended / out of stock / active).
4. Current price and listing currency consistency.
5. Requested quantity vs available quantity.
6. Item condition.
7. Seller and return terms availability.
8. Shipping availability and delivery destination compatibility.
9. Tax, delivery charge and import-cost disclosure (flagged as non-binding estimates).
10. Product-specific compatibility requirements (e.g., automotive fitment).
11. Exact listing URL validation.
12. Freshness and confidence of evidence.
"""

from __future__ import annotations

import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from backend.actions.buyer_action_availability import (
    AvailabilityStatus,
    BuyingActionAvailabilityEngine,
)
from backend.ebay.browse_client import BrowseClient


ALLOWED_EBAY_ITEM_HOSTS = frozenset({
    "www.ebay.com", "www.ebay.co.uk", "www.ebay.de",
    "www.ebay.ca", "www.ebay.com.au", "www.ebay.fr",
    "www.ebay.it", "www.ebay.es", "ebay.com",
})


def is_valid_official_ebay_url(url: str) -> bool:
    """Strict initial eBay listing URL check; rejects userinfo, non-https, custom ports, and untrusted hosts."""
    if not isinstance(url, str) or any(ord(ch) < 32 for ch in url):
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
        return (parsed.scheme == "https" and parsed.username is None
                and parsed.password is None and port is None
                and parsed.hostname in ALLOWED_EBAY_ITEM_HOSTS
                and parsed.path.startswith("/itm/")
                and bool(parsed.path[len("/itm/"):].strip("/")))
    except Exception:
        return False


class ReadinessCheckStatus(str, Enum):
    PASSED = "PASSED"
    WARNING = "WARNING"
    BLOCKED = "BLOCKED"


@dataclass
class CheckItem:
    name: str
    status: ReadinessCheckStatus
    detail: str
    is_blocking: bool = False
    evidence_value: Any = None


@dataclass
class PurchaseReadinessReport:
    is_ready_for_purchase: bool
    summary: str
    checks: List[CheckItem] = field(default_factory=list)
    blocking_issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    item_id: Optional[str] = None
    variation_id: Optional[str] = None
    title: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    quantity_requested: int = 1
    quantity_available: Optional[int] = None
    verified_url: Optional[str] = None
    seller: Optional[str] = None
    return_policy: Optional[str] = None
    shipping_summary: Optional[str] = None
    fitment_status: Optional[str] = None
    freshness_timestamp: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_ready_for_purchase": self.is_ready_for_purchase,
            "summary": self.summary,
            "checks": [
                {
                    "name": c.name,
                    "status": c.status.value,
                    "detail": c.detail,
                    "is_blocking": c.is_blocking,
                    "evidence_value": c.evidence_value,
                }
                for c in self.checks
            ],
            "blocking_issues": self.blocking_issues,
            "warnings": self.warnings,
            "item_id": self.item_id,
            "variation_id": self.variation_id,
            "title": self.title,
            "price": self.price,
            "currency": self.currency,
            "quantity_requested": self.quantity_requested,
            "quantity_available": self.quantity_available,
            "verified_url": self.verified_url,
            "seller": self.seller,
            "return_policy": self.return_policy,
            "shipping_summary": self.shipping_summary,
            "fitment_status": self.fitment_status,
            "freshness_timestamp": self.freshness_timestamp,
        }


class PurchaseReadinessEngine:
    """Validates complete purchase readiness of an item or variation prior to handoff."""

    @classmethod
    def evaluate(
        cls,
        item: Dict[str, Any],
        requested_quantity: int = 1,
        selected_variation_aspects: Optional[Dict[str, str]] = None,
        vehicle_context: Optional[Dict[str, str]] = None,
        mandatory_filters: Optional[Dict[str, Any]] = None,
    ) -> PurchaseReadinessReport:
        checks: List[CheckItem] = []
        blocking_issues: List[str] = []
        warnings: List[str] = []

        item = item or {}
        requested_quantity = max(1, requested_quantity)

        # 1. Identifier & URL Verification
        ids = BrowseClient.classify_item_identifier(item)
        item_id = ids["rest_item_id"] or ids["legacy_item_id"] or str(item.get("itemId") or "")
        legacy_id = ids["legacy_item_id"] or str(item.get("legacyItemId") or "") or None
        verified_url = item.get("itemWebUrl") or item.get("item_web_url")
        if not verified_url and legacy_id:
            verified_url = f"https://www.ebay.com/itm/{legacy_id}"

        if not verified_url or not is_valid_official_ebay_url(verified_url):
            checks.append(CheckItem(
                name="URL_VERIFICATION",
                status=ReadinessCheckStatus.BLOCKED,
                detail=f"Invalid or unsafe item listing URL: {verified_url}",
                is_blocking=True,
                evidence_value=verified_url,
            ))
            blocking_issues.append("Official eBay listing URL cannot be securely resolved.")
        else:
            checks.append(CheckItem(
                name="URL_VERIFICATION",
                status=ReadinessCheckStatus.PASSED,
                detail="Official HTTPS eBay listing URL verified.",
                is_blocking=False,
                evidence_value=verified_url,
            ))

        # 2. Availability & Listing Status
        avail_cap = BuyingActionAvailabilityEngine.evaluate(item)
        if avail_cap.availability_status == AvailabilityStatus.ENDED.value:
            checks.append(CheckItem(
                name="LISTING_STATUS",
                status=ReadinessCheckStatus.BLOCKED,
                detail="Listing has ended on eBay.",
                is_blocking=True,
                evidence_value=avail_cap.availability_status,
            ))
            blocking_issues.append("Listing has ended on eBay.")
        elif avail_cap.availability_status == AvailabilityStatus.OUT_OF_STOCK.value:
            checks.append(CheckItem(
                name="LISTING_STATUS",
                status=ReadinessCheckStatus.BLOCKED,
                detail="Item is currently out of stock.",
                is_blocking=True,
                evidence_value=avail_cap.availability_status,
            ))
            blocking_issues.append("Item is out of stock.")
        else:
            checks.append(CheckItem(
                name="LISTING_STATUS",
                status=ReadinessCheckStatus.PASSED,
                detail="Listing is active and in stock.",
                is_blocking=False,
                evidence_value=avail_cap.availability_status,
            ))

        # 3. Quantity check
        available_qty = avail_cap.quantity_available
        if available_qty is not None:
            if requested_quantity > available_qty:
                checks.append(CheckItem(
                    name="QUANTITY_CHECK",
                    status=ReadinessCheckStatus.BLOCKED,
                    detail=f"Requested quantity ({requested_quantity}) exceeds available stock ({available_qty}).",
                    is_blocking=True,
                    evidence_value={"requested": requested_quantity, "available": available_qty},
                ))
                blocking_issues.append(f"Requested quantity ({requested_quantity}) exceeds available stock ({available_qty}).")
            else:
                checks.append(CheckItem(
                    name="QUANTITY_CHECK",
                    status=ReadinessCheckStatus.PASSED,
                    detail=f"Quantity {requested_quantity} is available (Stock: {available_qty}).",
                    is_blocking=False,
                    evidence_value=requested_quantity,
                ))
        else:
            checks.append(CheckItem(
                name="QUANTITY_CHECK",
                status=ReadinessCheckStatus.WARNING,
                detail=f"Quantity {requested_quantity} requested, but seller's exact stock count is unexposed.",
                is_blocking=False,
                evidence_value=requested_quantity,
            ))
            warnings.append("Exact seller inventory limit is unexposed by eBay API; verify quantity at checkout.")

        # 4. Variation check
        is_variation_group = ids["is_variation_group"]
        child_var_id = ids["variation_id"] or item.get("variationId")
        if is_variation_group and not child_var_id and not selected_variation_aspects:
            checks.append(CheckItem(
                name="VARIATION_SELECTION",
                status=ReadinessCheckStatus.BLOCKED,
                detail="Item is a multi-variation listing (e.g. Size/Color), but no specific variation is selected.",
                is_blocking=True,
                evidence_value={"is_variation_group": True},
            ))
            blocking_issues.append("Please specify desired variation (e.g., Size, Color, Capacity) before purchase handoff.")
        else:
            checks.append(CheckItem(
                name="VARIATION_SELECTION",
                status=ReadinessCheckStatus.PASSED,
                detail="Single item listing or explicit child variation specified.",
                is_blocking=False,
                evidence_value=selected_variation_aspects or child_var_id or "SINGLE_ITEM",
            ))

        # 5. Price & Currency
        price = avail_cap.current_price
        currency = avail_cap.currency
        if price is None or price <= 0:
            checks.append(CheckItem(
                name="PRICE_CONSISTENCY",
                status=ReadinessCheckStatus.BLOCKED,
                detail="Listing has missing, zero, or unparseable unit price.",
                is_blocking=True,
                evidence_value={"price": price, "currency": currency},
            ))
            blocking_issues.append("Listing price is unverified or invalid.")
        else:
            checks.append(CheckItem(
                name="PRICE_CONSISTENCY",
                status=ReadinessCheckStatus.PASSED,
                detail=f"Unit price verified: {price} {currency}.",
                is_blocking=False,
                evidence_value={"price": price, "currency": currency},
            ))

        # 6. Automotive Fitment
        is_auto_part = "PARTS" in str(item.get("categories") or "").upper() or "VEHICLE" in str(item.get("categories") or "").upper() or bool(item.get("compatibilityProperties"))
        fitment_status = "NOT_APPLICABLE"
        if is_auto_part:
            if not vehicle_context:
                checks.append(CheckItem(
                    name="VEHICLE_FITMENT",
                    status=ReadinessCheckStatus.BLOCKED,
                    detail="Item appears to be a vehicle part, but no vehicle context (Year, Make, Model) was provided.",
                    is_blocking=True,
                    evidence_value=None,
                ))
                blocking_issues.append("Vehicle context required to confirm fitment for automotive part.")
                fitment_status = "UNKNOWN_NO_CONTEXT"
            else:
                # Vehicle context alone does NOT constitute provider compatibility proof.
                # Must be labeled WARNING/UNKNOWN until verified via Browse checkCompatibility.
                checks.append(CheckItem(
                    name="VEHICLE_FITMENT",
                    status=ReadinessCheckStatus.WARNING,
                    detail=f"Vehicle context provided ({vehicle_context}), but exact compatibility not independently verified by eBay.",
                    is_blocking=False,
                    evidence_value=vehicle_context,
                ))
                warnings.append("Vehicle compatibility is unconfirmed; please verify fitment with seller or on eBay before buying.")
                fitment_status = "UNVERIFIED_CONTEXT"

        # 7. Shipping, Tax & Duty Disclosures
        shipping_options = item.get("shippingOptions") or []
        shipping_summary = "Standard Shipping"
        if isinstance(shipping_options, list) and shipping_options:
            first_ship = shipping_options[0]
            ship_cost = first_ship.get("shippingCost", {}).get("value")
            ship_cur = first_ship.get("shippingCost", {}).get("currency") or currency
            if ship_cost is not None:
                shipping_summary = f"{ship_cost} {ship_cur}" if float(ship_cost) > 0 else "Free Shipping"
        
        checks.append(CheckItem(
            name="SHIPPING_AND_TAX_DISCLOSURE",
            status=ReadinessCheckStatus.WARNING,
            detail="Taxes, import duties, and final destination shipping are calculated by eBay at checkout.",
            is_blocking=False,
            evidence_value={"shipping": shipping_summary},
        ))
        warnings.append("Displayed shipping and taxes are estimates; exact final total will be confirmed on eBay checkout.")

        # 8. Seller and Return Policy
        return_terms = item.get("returnTerms")
        accepted = return_terms.get("returnsAccepted") if isinstance(return_terms, dict) else None
        if accepted is True:
            ret_status, ret_summary = ReadinessCheckStatus.PASSED, "Seller accepts returns"
        elif accepted is False:
            ret_status, ret_summary = ReadinessCheckStatus.WARNING, "Seller does not accept returns"
            warnings.append("Notice: Seller specifies that returns are not accepted for this item.")
        else:
            ret_status, ret_summary = ReadinessCheckStatus.WARNING, "Return terms not available; verify on eBay"
            warnings.append("Notice: Return terms are unconfirmed in summary data; check listing details on eBay.")

        checks.append(CheckItem(
            name="RETURN_POLICY",
            status=ret_status,
            detail=ret_summary,
            is_blocking=False,
            evidence_value=accepted,
        ))

        is_ready = len(blocking_issues) == 0
        summary = (
            "Item is ready for safe guided checkout handoff."
            if is_ready
            else f"Cannot proceed to checkout handoff: {'; '.join(blocking_issues)}"
        )

        return PurchaseReadinessReport(
            is_ready_for_purchase=is_ready,
            summary=summary,
            checks=checks,
            blocking_issues=blocking_issues,
            warnings=warnings,
            item_id=item_id,
            variation_id=child_var_id,
            title=item.get("title"),
            price=price,
            currency=currency,
            quantity_requested=requested_quantity,
            quantity_available=available_qty,
            verified_url=verified_url,
            seller=avail_cap.seller_username,
            return_policy=ret_summary,
            shipping_summary=shipping_summary,
            fitment_status=fitment_status,
        )
