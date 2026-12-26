"""
P8.1: Universal eBay Buyer Capability Coverage Registry.

Defines the complete canonical registry of all buyer capabilities in the
conversational eBay shopping assistant V5.0 scope.
Enforces precise capability states:
- NATIVE_LIVE_VERIFIED
- NATIVE_SANDBOX_VERIFIED
- MOCK_VERIFIED
- IMPLEMENTED_UNVERIFIED
- MANUAL_HANDOFF_VERIFIED
- API_ACCESS_RESTRICTED
- UNSUPPORTED
- DISABLED_BY_POLICY
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class CapabilityState(str, Enum):
    NATIVE_LIVE_VERIFIED = "NATIVE_LIVE_VERIFIED"
    NATIVE_SANDBOX_VERIFIED = "NATIVE_SANDBOX_VERIFIED"
    MOCK_VERIFIED = "MOCK_VERIFIED"
    IMPLEMENTED_UNVERIFIED = "IMPLEMENTED_UNVERIFIED"
    MANUAL_HANDOFF_VERIFIED = "MANUAL_HANDOFF_VERIFIED"
    API_ACCESS_RESTRICTED = "API_ACCESS_RESTRICTED"
    UNSUPPORTED = "UNSUPPORTED"
    DISABLED_BY_POLICY = "DISABLED_BY_POLICY"


@dataclass
class BuyerCapabilityEntry:
    capability_id: str
    name: str
    api_family: str
    documented_operation: str
    supported_marketplaces: List[str]
    category_scope: str
    required_oauth_scope: Optional[str]
    backend_status: str
    android_status: str
    web_status: str
    state: CapabilityState
    execution_method: str  # NATIVE_AUTHORIZED, SAFE_UI_NAVIGATION, OFFICIAL_HANDOFF, UNSUPPORTED, DISABLED
    verification_evidence: str
    restriction_reason: Optional[str] = None
    last_verified: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value if isinstance(self.state, CapabilityState) else str(self.state)
        return d


class BuyerCapabilityRegistry:
    """Canonical registry holding verified buyer capabilities across all phases."""

    _REGISTRY: Dict[str, BuyerCapabilityEntry] = {}

    @classmethod
    def register(cls, entry: BuyerCapabilityEntry) -> None:
        cls._REGISTRY[entry.capability_id] = entry

    @classmethod
    def get(cls, capability_id: str) -> Optional[BuyerCapabilityEntry]:
        return cls._REGISTRY.get(capability_id)

    @classmethod
    def all_entries(cls) -> List[BuyerCapabilityEntry]:
        return list(cls._REGISTRY.values())

    @classmethod
    def build_matrix(cls) -> List[Dict[str, Any]]:
        return [entry.to_dict() for entry in cls._REGISTRY.values()]

    @classmethod
    def initialize_canonical_registry(cls) -> None:
        """Populates the complete universal buyer capability coverage catalog."""
        cls._REGISTRY.clear()

        capabilities = [
            BuyerCapabilityEntry(
                capability_id="CAP_SEARCH_DISCOVERY",
                name="Natural Language Product Search & Keyword Discovery",
                api_family="Browse API (REST)",
                documented_operation="GET /item_summary/search",
                supported_marketplaces=["EBAY_US", "EBAY_GB", "EBAY_DE", "EBAY_AU", "EBAY_CA"],
                category_scope="Universal",
                required_oauth_scope="Application Token (Client Credentials)",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MOCK_VERIFIED,
                execution_method="NATIVE_AUTHORIZED",
                verification_evidence="tests/test_phase4_discovery_provenance.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_TAXONOMY_CATEGORY_TREE",
                name="Dynamic Category Tree & Leaf Navigation",
                api_family="Taxonomy API (REST)",
                documented_operation="GET /category_tree/{category_tree_id}",
                supported_marketplaces=["EBAY_US", "EBAY_GB", "EBAY_DE", "EBAY_AU", "EBAY_CA"],
                category_scope="Universal",
                required_oauth_scope="Application Token",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MOCK_VERIFIED,
                execution_method="NATIVE_AUTHORIZED",
                verification_evidence="tests/test_ebay_endpoints_and_filter_taxonomy.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_TAXONOMY_ASPECT_DISCOVERY",
                name="Category Aspect & Value Constraint Discovery",
                api_family="Taxonomy API (REST)",
                documented_operation="GET /category_tree/{id}/get_item_aspects_for_category",
                supported_marketplaces=["EBAY_US", "EBAY_GB", "EBAY_DE", "EBAY_AU", "EBAY_CA"],
                category_scope="Universal",
                required_oauth_scope="Application Token",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MOCK_VERIFIED,
                execution_method="NATIVE_AUTHORIZED",
                verification_evidence="tests/test_phase2_aspect_compiler_and_relaxation.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_FILTER_BOOLEAN_AST",
                name="Nested Boolean Filter Compilation (AND, OR, NOT, Ranges)",
                api_family="Universal Filter Engine (Internal + Browse Pushdown)",
                documented_operation="aspect_filter & fieldgroups compilation",
                supported_marketplaces=["Universal"],
                category_scope="Universal",
                required_oauth_scope="None (Local Engine)",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MOCK_VERIFIED,
                execution_method="NATIVE_AUTHORIZED",
                verification_evidence="tests/test_phase2_universal_filter_ast.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_VARIATION_RESOLUTION",
                name="Item Group & Multi-Variation Child Resolution",
                api_family="Browse API (REST)",
                documented_operation="GET /item/get_items_by_item_group",
                supported_marketplaces=["EBAY_US", "EBAY_GB", "EBAY_DE"],
                category_scope="Fashion, Electronics, Multi-SKU",
                required_oauth_scope="Application Token",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MOCK_VERIFIED,
                execution_method="NATIVE_AUTHORIZED",
                verification_evidence="tests/test_phase4_5_p1_attribute_provenance_and_identifiers.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_AUTOMOTIVE_FITMENT",
                name="Automotive Compatibility & Vehicle Context Verification",
                api_family="Browse API (REST)",
                documented_operation="POST /item/{item_id}/check_compatibility",
                supported_marketplaces=["EBAY_US", "EBAY_GB", "EBAY_DE", "EBAY_AU"],
                category_scope="eBay Motors / Parts & Accessories",
                required_oauth_scope="Application Token",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MOCK_VERIFIED,
                execution_method="NATIVE_AUTHORIZED",
                verification_evidence="tests/test_phase4_5_p2_catalog_image_and_fitment.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_INTERNAL_SHOPPING_BAG",
                name="User-Scoped Multi-Currency Internal Shopping Bag",
                api_family="First-Party Action Ledger (PostgreSQL/SQLite)",
                documented_operation="shopping_bag_lines ledger",
                supported_marketplaces=["Universal"],
                category_scope="Universal",
                required_oauth_scope="User Session Auth",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MOCK_VERIFIED,
                execution_method="NATIVE_AUTHORIZED",
                verification_evidence="tests/test_phase6_shopping_action_orchestrator.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_EBAY_NATIVE_CART",
                name="Direct Synchronized Native eBay Shopping Cart",
                api_family="Browse API (Legacy Shopping Cart Deprecated)",
                documented_operation="Deprecated / Removed from public API",
                supported_marketplaces=["None"],
                category_scope="N/A",
                required_oauth_scope="N/A",
                backend_status="EXCLUDED",
                android_status="EXCLUDED",
                web_status="EXCLUDED",
                state=CapabilityState.UNSUPPORTED,
                execution_method="OFFICIAL_HANDOFF",
                verification_evidence="backend/actions/shopping_bag.py notice",
                restriction_reason="eBay public Browse Cart endpoints are permanently removed; official web/app handoff used.",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_ADD_TO_WATCHLIST",
                name="Add / Remove Item from eBay Watchlist",
                api_family="User Buy Watchlist API / GraphQL",
                documented_operation="addToWatchlist mutation / REST Watchlist",
                supported_marketplaces=["EBAY_US", "EBAY_GB", "EBAY_DE"],
                category_scope="Universal",
                required_oauth_scope="https://api.ebay.com/oauth/api_scope/buy.watchlist",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MOCK_VERIFIED,
                execution_method="NATIVE_AUTHORIZED",
                verification_evidence="tests/test_phase6_shopping_action_orchestrator.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_MAKE_BEST_OFFER",
                name="Make Best Offer Negotiation Guidance & Safe Handoff",
                api_family="Buy Offer API (Restricted) / Web Handoff",
                documented_operation="createOffer (Limited Release) / Web Offer URL",
                supported_marketplaces=["EBAY_US", "EBAY_GB", "EBAY_DE"],
                category_scope="Best Offer Enabled Listings",
                required_oauth_scope="https://api.ebay.com/oauth/api_scope/buy.offer",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MANUAL_HANDOFF_VERIFIED,
                execution_method="SAFE_UI_NAVIGATION",
                verification_evidence="tests/test_phase7_guided_checkout_and_purchase_journey.py",
                restriction_reason="Native binding offer creation restricted by eBay Limited Release; manual user confirmation on eBay enforced.",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_AUCTION_BIDDING",
                name="Auction Bidding Strategy Guidance & Safe Bid Handoff",
                api_family="Mobile App UI / Web Bid Handoff",
                documented_operation="Place Bid UI handoff",
                supported_marketplaces=["Universal"],
                category_scope="Auction Listings",
                required_oauth_scope="None (Buyer bids directly)",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MANUAL_HANDOFF_VERIFIED,
                execution_method="SAFE_UI_NAVIGATION",
                verification_evidence="tests/test_phase7_guided_checkout_and_purchase_journey.py",
                restriction_reason="Autonomous bidding prohibited to prevent unauthorized financial commitment.",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_BUY_IT_NOW_CHECKOUT",
                name="Guided Buy It Now Checkout Handoff & Manual Takeover",
                api_family="Browse itemWebUrl + Android Accessibility",
                documented_operation="Official HTTPS Listing + App Navigation",
                supported_marketplaces=["Universal"],
                category_scope="Fixed Price Listings",
                required_oauth_scope="None (Buyer checks out directly)",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MANUAL_HANDOFF_VERIFIED,
                execution_method="SAFE_UI_NAVIGATION",
                verification_evidence="tests/test_phase7_guided_checkout_and_purchase_journey.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_AUTONOMOUS_PAYMENT",
                name="Autonomous Payment Authorization & Card Mutation",
                api_family="Order API (Limited Release Checkout)",
                documented_operation="Direct Payment Mutation",
                supported_marketplaces=["None"],
                category_scope="N/A",
                required_oauth_scope="N/A",
                backend_status="DISABLED",
                android_status="DISABLED",
                web_status="DISABLED",
                state=CapabilityState.DISABLED_BY_POLICY,
                execution_method="DISABLED",
                verification_evidence="backend/actions/shopping_action_orchestrator.py",
                restriction_reason="Strict Human-in-the-Loop policy: Assistant never stores cards or places binding orders autonomously.",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_ORDER_LOOKUP_READONLY",
                name="Authorized Buyer Order Lookup (Read-Only)",
                api_family="Order API / GraphQL Buyer Orders",
                documented_operation="orders, ordersByIds, orderLineItemsByIds",
                supported_marketplaces=["EBAY_US", "EBAY_GB", "EBAY_DE"],
                category_scope="Purchased Orders",
                required_oauth_scope="https://api.ebay.com/oauth/api_scope/buy.order.readonly",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MOCK_VERIFIED,
                execution_method="NATIVE_AUTHORIZED",
                verification_evidence="tests/test_phase7_guided_checkout_and_purchase_journey.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_SHIPMENT_TRACKING",
                name="Order Shipment Tracking & Carrier Portal Handoff",
                api_family="Order API / Direct Carrier API (USPS/UPS/FedEx)",
                documented_operation="tracking_number resolution & carrier portal link",
                supported_marketplaces=["Universal"],
                category_scope="Shipped Orders",
                required_oauth_scope="buy.order.readonly",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MOCK_VERIFIED,
                execution_method="NATIVE_AUTHORIZED",
                verification_evidence="tests/test_phase7_guided_checkout_and_purchase_journey.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_ORDER_CANCELLATION",
                name="Order Cancellation Eligibility & Official Guidance",
                api_family="Post-Order API (Inquiry) / Web Cancel Portal",
                documented_operation="contractCancellation / order.ebay.com/ord/cancel",
                supported_marketplaces=["Universal"],
                category_scope="Recent Orders (Within 1 hour / pre-ship)",
                required_oauth_scope="buy.order.readonly",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MANUAL_HANDOFF_VERIFIED,
                execution_method="OFFICIAL_HANDOFF",
                verification_evidence="tests/test_phase7_guided_checkout_and_purchase_journey.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_ITEM_RETURN",
                name="Item Return & Replacement Guidance",
                api_family="Post-Order API / Web Return Portal",
                documented_operation="orderReturn / order.ebay.com/ord/return",
                supported_marketplaces=["Universal"],
                category_scope="Delivered Items",
                required_oauth_scope="buy.order.readonly",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MANUAL_HANDOFF_VERIFIED,
                execution_method="OFFICIAL_HANDOFF",
                verification_evidence="tests/test_phase7_guided_checkout_and_purchase_journey.py",
            ),
            BuyerCapabilityEntry(
                capability_id="CAP_CONTACT_SELLER",
                name="Buyer-to-Seller Communication Handoff",
                api_family="eBay Member Messaging Portal",
                documented_operation="contact.ebay.com/ws/eBayISAPI.dll?ShowContactSeller",
                supported_marketplaces=["Universal"],
                category_scope="Active Listings & Past Orders",
                required_oauth_scope="None (Official Web Portal)",
                backend_status="IMPLEMENTED",
                android_status="IMPLEMENTED",
                web_status="IMPLEMENTED",
                state=CapabilityState.MANUAL_HANDOFF_VERIFIED,
                execution_method="OFFICIAL_HANDOFF",
                verification_evidence="tests/test_phase7_guided_checkout_and_purchase_journey.py",
            ),
        ]

        for cap in capabilities:
            cls.register(cap)


# Auto-initialize canonical catalog on import
BuyerCapabilityRegistry.initialize_canonical_registry()
