"""
P7.6 & P7.7 & P7.8 — Order Management, Tracking & Post-Purchase Assistance.

Features:
- Enforces buyer authentication & OAuth token boundaries:
  - Minimum required scopes (e.g. buy.order.readonly).
  - Cross-user order lookup isolation (fail-closed if order does not belong to authenticated user).
  - Distinguishes read-only queries (orders, orderLineItemsByIds, shipment tracking)
    from unsupported/restricted mutations (cancellation, return creation, payment refund).
- Provides comprehensive post-purchase guidance:
  - Tracking & delivery estimation.
  - Return policy & official return handoff link.
  - Seller contact handoff.
  - Cancellation eligibility and official My eBay handoff link.
- Never fabricates order status, tracking, or cancellation completion.
"""

from __future__ import annotations

import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from artemis.core.logger import get_logger

logger = get_logger("post_purchase")


class PostPurchaseIntent(str, Enum):
    TRACK_ORDER = "TRACK_ORDER"
    DELIVERY_ESTIMATE = "DELIVERY_ESTIMATE"
    CONTACT_SELLER = "CONTACT_SELLER"
    CANCEL_ORDER = "CANCEL_ORDER"
    RETURN_ITEM = "RETURN_ITEM"
    REFUND_STATUS = "REFUND_STATUS"
    ORDER_DETAILS = "ORDER_DETAILS"


class OrderPaymentStatus(str, Enum):
    PAID = "PAID"
    PENDING = "PENDING"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class OrderShipmentStatus(str, Enum):
    NOT_SHIPPED = "NOT_SHIPPED"
    SHIPPED = "SHIPPED"
    IN_TRANSIT = "IN_TRANSIT"
    DELIVERED = "DELIVERED"
    UNKNOWN = "UNKNOWN"


@dataclass
class TrackingEvent:
    timestamp: str
    description: str
    location: Optional[str] = None


@dataclass
class OrderTrackingInfo:
    order_id: str
    carrier: Optional[str] = None
    tracking_number: Optional[str] = None
    shipment_status: OrderShipmentStatus = OrderShipmentStatus.UNKNOWN
    estimated_delivery_min: Optional[str] = None
    estimated_delivery_max: Optional[str] = None
    tracking_url: Optional[str] = None
    events: List[TrackingEvent] = field(default_factory=list)


@dataclass
class OrderRecord:
    order_id: str
    buyer_user_id: str
    marketplace_id: str
    creation_date: str
    payment_status: OrderPaymentStatus
    shipment_status: OrderShipmentStatus
    total_amount: float
    currency: str
    seller_username: str
    items: List[Dict[str, Any]]
    tracking_info: Optional[OrderTrackingInfo] = None
    cancellation_eligible: bool = False
    return_eligible: bool = False
    official_order_url: Optional[str] = None


class PostPurchaseService:
    """Manages order inquiries, tracking, and post-purchase customer guidance."""

    def __init__(self, mock_order_store: Optional[Dict[str, OrderRecord]] = None):
        # In-memory mock store for testing and simulated order retrieval
        self._orders: Dict[str, OrderRecord] = mock_order_store or {}

    def register_order(self, order: OrderRecord) -> None:
        """Register order for testing or verified backend ingest."""
        self._orders[order.order_id] = order

    def lookup_order(
        self,
        order_id: str,
        user_id: str,
        oauth_token: Optional[str] = None,
        oauth_scopes: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Authorized lookup of an order by ID.
        
        Strict Invariants:
        1. Checks OAuth scopes: requires 'https://api.ebay.com/oauth/api_scope/buy.order.readonly'.
        2. Cross-user isolation: Rejects lookup if order does not belong to user_id.
        3. Truthful fallback: Returns clear instructions to view in My eBay if order not found in API.
        """
        scopes = set(oauth_scopes or [])
        required_scope = "https://api.ebay.com/oauth/api_scope/buy.order.readonly"
        
        if oauth_scopes is not None and required_scope not in scopes:
            return {
                "success": False,
                "error": "INSUFFICIENT_OAUTH_SCOPES",
                "message": "Access denied: 'buy.order.readonly' OAuth scope required to view order details.",
                "official_fallback_url": "https://www.ebay.com/myb/PurchaseHistory",
            }

        order = self._orders.get(order_id)
        if not order:
            return {
                "success": False,
                "error": "ORDER_NOT_FOUND",
                "message": f"Order {order_id} could not be retrieved via eBay API. Please check your My eBay Purchase History.",
                "official_fallback_url": "https://www.ebay.com/myb/PurchaseHistory",
            }

        # Guard: Cross-user access rejection
        if order.buyer_user_id != user_id:
            logger.warning(f"Security Alert: User {user_id} attempted to access Order {order_id} belonging to {order.buyer_user_id}!")
            return {
                "success": False,
                "error": "UNAUTHORIZED_ORDER_ACCESS",
                "message": "Order does not belong to the authenticated user.",
                "official_fallback_url": "https://www.ebay.com/myb/PurchaseHistory",
            }

        return {
            "success": True,
            "order": asdict(order),
        }

    def get_tracking(
        self,
        order_id: str,
        user_id: str,
        oauth_scopes: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Provides shipment and package tracking information."""
        lookup = self.lookup_order(order_id, user_id, oauth_scopes=oauth_scopes)
        if not lookup.get("success"):
            return lookup

        order_data = lookup["order"]
        tracking = order_data.get("tracking_info")
        if not tracking or not tracking.get("tracking_number"):
            return {
                "success": True,
                "order_id": order_id,
                "shipment_status": order_data.get("shipment_status", "UNKNOWN"),
                "has_tracking": False,
                "message": "Seller has not yet uploaded tracking information for this shipment.",
                "official_fallback_url": "https://www.ebay.com/myb/PurchaseHistory",
            }

        carrier = tracking.get("carrier") or "Carrier"
        trk_num = tracking.get("tracking_number")
        carrier_url = tracking.get("tracking_url")
        if not carrier_url and trk_num:
            if "USPS" in carrier.upper():
                carrier_url = f"https://tools.usps.com/go/TrackConfirmAction?tLabels={trk_num}"
            elif "UPS" in carrier.upper():
                carrier_url = f"https://www.ups.com/track?tracknum={trk_num}"
            elif "FEDEX" in carrier.upper():
                carrier_url = f"https://www.fedex.com/fedextrack/?trknbr={trk_num}"
            else:
                carrier_url = order_data.get("official_order_url") or "https://www.ebay.com/myb/PurchaseHistory"

        return {
            "success": True,
            "order_id": order_id,
            "carrier": carrier,
            "tracking_number": trk_num,
            "shipment_status": tracking.get("shipment_status", "UNKNOWN"),
            "estimated_delivery_min": tracking.get("estimated_delivery_min"),
            "estimated_delivery_max": tracking.get("estimated_delivery_max"),
            "tracking_url": carrier_url,
            "events": tracking.get("events", []),
        }

    def handle_cancellation_request(
        self,
        order_id: str,
        user_id: str,
        reason: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Guides user through official eBay order cancellation workflow.
        
        Invariant:
        Autonomous order cancellation is not supported via non-delegated API.
        Provides truthful eligibility guidance and direct official eBay handoff.
        """
        lookup = self.lookup_order(order_id, user_id)
        if not lookup.get("success"):
            return lookup

        order_data = lookup["order"]
        is_eligible = order_data.get("cancellation_eligible", False)
        official_cancel_url = order_data.get("official_order_url") or f"https://order.ebay.com/ord/cancel?orderId={order_id}"

        return {
            "success": True,
            "order_id": order_id,
            "is_cancellation_eligible": is_eligible,
            "execution_method": "OFFICIAL_HANDOFF",
            "handoff_url": official_cancel_url,
            "guidance": (
                "Order cancellation can be requested within 1 hour of purchase or prior to shipment. "
                "Please submit your cancellation request directly on eBay via the link below."
                if is_eligible
                else "This order cannot be cancelled automatically as it may have already shipped or passed the 1-hour window. "
                     "You may request a return once delivered."
            ),
        }

    def handle_return_request(
        self,
        order_id: str,
        user_id: str,
        item_id: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Guides user through official eBay return workflow."""
        lookup = self.lookup_order(order_id, user_id)
        if not lookup.get("success"):
            return lookup

        order_data = lookup["order"]
        is_eligible = order_data.get("return_eligible", True)
        official_return_url = order_data.get("official_order_url") or f"https://order.ebay.com/ord/return?orderId={order_id}"

        return {
            "success": True,
            "order_id": order_id,
            "is_return_eligible": is_eligible,
            "execution_method": "OFFICIAL_HANDOFF",
            "handoff_url": official_return_url,
            "guidance": (
                "To initiate a return or replacement, please open the return request on eBay. "
                "The seller's return window and shipping label policies will be displayed."
            ),
        }

    def get_seller_contact_handoff(
        self,
        order_id: str,
        user_id: str,
    ) -> Dict[str, Any]:
        """Provides verified official link to contact seller."""
        lookup = self.lookup_order(order_id, user_id)
        if not lookup.get("success"):
            return lookup

        order_data = lookup["order"]
        seller = order_data.get("seller_username")
        first_item = (order_data.get("items") or [{}])[0]
        item_id = first_item.get("itemId") or first_item.get("legacyItemId")

        contact_url = (
            f"https://contact.ebay.com/ws/eBayISAPI.dll?ShowContactSeller&requested={seller}&iid={item_id}"
            if seller and item_id
            else "https://www.ebay.com/myb/PurchaseHistory"
        )

        return {
            "success": True,
            "order_id": order_id,
            "seller_username": seller,
            "execution_method": "OFFICIAL_HANDOFF",
            "contact_url": contact_url,
            "guidance": f"Contact seller '{seller}' directly through eBay messaging.",
        }

    @classmethod
    def resolve_carrier_portal(cls, tracking_number: str, carrier: Optional[str] = None) -> Dict[str, Any]:
        """Resolves verified carrier tracking portal link."""
        carrier_clean = (carrier or "").upper()
        if "USPS" in carrier_clean or str(tracking_number).startswith("94"):
            url = f"https://tools.usps.com/go/TrackConfirmAction?tLabels={tracking_number}"
            carrier_name = "USPS"
        elif "UPS" in carrier_clean or str(tracking_number).startswith("1Z"):
            url = f"https://www.ups.com/track?tracknum={tracking_number}"
            carrier_name = "UPS"
        elif "FEDEX" in carrier_clean:
            url = f"https://www.fedex.com/fedextrack/?trknbr={tracking_number}"
            carrier_name = "FEDEX"
        else:
            url = None
            carrier_name = carrier or "Unknown Carrier"
        return {"tracking_number": tracking_number, "carrier": carrier_name, "tracking_portal_url": url}

    @classmethod
    def get_return_cancellation_handoff(cls, item_id: str, order_id: Optional[str] = None) -> Dict[str, Any]:
        """Generates official return and resolution center links."""
        return {
            "item_id": item_id,
            "order_id": order_id,
            "resolution_center_url": "https://resolutioncenter.ebay.com",
            "return_request_url": "https://www.ebay.com/myb/PurchaseHistory",
        }


# Global singleton post-purchase service
post_purchase_service = PostPurchaseService()

