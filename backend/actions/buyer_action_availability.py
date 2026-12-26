"""
P7.1 — Universal Buying Action Availability Engine.

Inspects official Browse API item details and buyingOptions values to identify
which buying options and user actions are actually available for each selected item.
Differentiates FIXED_PRICE, AUCTION, BEST_OFFER, CLASSIFIED_AD, stock availability,
seller restrictions, marketplace boundaries, and required OAuth scopes.

Each operation maps to an execution method:
- NATIVE_AUTHORIZED
- SAFE_UI_NAVIGATION
- OFFICIAL_HANDOFF
- UNSUPPORTED
- UNVERIFIED
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from backend.ebay.browse_client import BrowseClient


class BuyerActionType(str, Enum):
    FIXED_PRICE_BUY = "FIXED_PRICE_BUY"
    AUCTION_BID = "AUCTION_BID"
    MAKE_BEST_OFFER = "MAKE_BEST_OFFER"
    ADD_TO_CART = "ADD_TO_CART"
    ADD_TO_WATCHLIST = "ADD_TO_WATCHLIST"
    CONTACT_SELLER = "CONTACT_SELLER"
    VIEW_SIMILAR = "VIEW_SIMILAR"
    CLASSIFIED_INQUIRY = "CLASSIFIED_INQUIRY"


class ExecutionMethod(str, Enum):
    NATIVE_AUTHORIZED = "NATIVE_AUTHORIZED"
    SAFE_UI_NAVIGATION = "SAFE_UI_NAVIGATION"
    OFFICIAL_HANDOFF = "OFFICIAL_HANDOFF"
    UNSUPPORTED = "UNSUPPORTED"
    UNVERIFIED = "UNVERIFIED"


class AvailabilityStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    OUT_OF_STOCK = "OUT_OF_STOCK"
    ENDED = "ENDED"
    RESTRICTED = "RESTRICTED"
    UNKNOWN = "UNKNOWN"


@dataclass
class ActionOptionCapability:
    action_type: str
    is_eligible: bool
    execution_method: str
    required_oauth_scope: Optional[str] = None
    authorization_state: str = "NOT_REQUIRED"  # NOT_REQUIRED, AUTHORIZED, UNAUTHORIZED, FORBIDDEN
    restriction_reason: Optional[str] = None
    button_label: str = ""
    target_url: Optional[str] = None


@dataclass
class BuyerActionCapability:
    item_id: str
    item_group_id: Optional[str] = None
    legacy_listing_id: Optional[str] = None
    child_variation_id: Optional[str] = None
    marketplace_id: str = "EBAY_US"
    buying_options: List[str] = field(default_factory=list)
    availability_status: str = AvailabilityStatus.AVAILABLE.value
    eligible_user_actions: List[str] = field(default_factory=list)
    action_capabilities: Dict[str, ActionOptionCapability] = field(default_factory=dict)
    supported_official_api_operation: Optional[str] = None
    required_oauth_scope: Optional[str] = None
    authorization_state: str = "UNVERIFIED"
    execution_method: str = ExecutionMethod.OFFICIAL_HANDOFF.value
    handoff_url: Optional[str] = None
    explanation_of_restrictions: List[str] = field(default_factory=list)
    quantity_available: Optional[int] = None
    current_price: Optional[float] = None
    currency: Optional[str] = None
    seller_username: Optional[str] = None
    verification_timestamp: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return d


class BuyingActionAvailabilityEngine:
    """Evaluates official listing data to compute actual buyer action availability."""

    SUPPORTED_BUYING_OPTIONS = {"FIXED_PRICE", "AUCTION", "BEST_OFFER", "CLASSIFIED_AD"}

    @classmethod
    def evaluate(
        cls,
        item: Dict[str, Any],
        user_auth_scopes: Optional[List[str]] = None,
        has_mobile_vision: bool = True,
    ) -> BuyerActionCapability:
        """Evaluate raw or normalized item record and build BuyerActionCapability."""
        item = item or {}
        user_scopes = set(user_auth_scopes or [])

        # 1. Classify identifiers
        ids = BrowseClient.classify_item_identifier(item)
        item_id = ids["rest_item_id"] or ids["legacy_item_id"] or str(item.get("itemId") or "UNKNOWN")
        legacy_id = ids["legacy_item_id"] or str(item.get("legacyItemId") or "") or None
        group_id = ids["item_group_id"]
        child_var_id = ids["variation_id"]

        # 2. Extract marketplace and listing status
        marketplace = str(item.get("marketplaceId") or item.get("marketplace_id") or "EBAY_US").upper().strip()
        handoff_url = (
            item.get("itemWebUrl")
            or item.get("item_web_url")
            or (f"https://www.ebay.com/itm/{legacy_id}" if legacy_id else None)
        )

        raw_buying_options = item.get("buyingOptions") or []
        if isinstance(raw_buying_options, str):
            raw_buying_options = [raw_buying_options]
        buying_options = [str(opt).upper().strip() for opt in raw_buying_options if opt]

        # Price & currency
        price_obj = item.get("price") or item.get("currentBidPrice") or {}
        current_price = None
        currency = None
        if isinstance(price_obj, dict):
            try:
                current_price = float(price_obj.get("value") or 0.0) if price_obj.get("value") is not None else None
            except (ValueError, TypeError):
                current_price = None
            currency = price_obj.get("currency")
        elif isinstance(price_obj, (int, float)):
            current_price = float(price_obj)
            currency = str(item.get("currency") or "USD")

        # Seller
        seller_obj = item.get("seller") or {}
        seller_username = seller_obj.get("username") if isinstance(seller_obj, dict) else str(item.get("seller_username") or "")

        # Quantity / availability
        estimated_avail_status = str(item.get("estimatedAvailabilities") or item.get("availabilityStatus") or "").upper()
        raw_qty = item.get("quantity") if item.get("quantity") is not None else item.get("availableQuantity")
        quantity_available = None
        if raw_qty is not None:
            try:
                quantity_available = int(raw_qty)
            except (ValueError, TypeError):
                quantity_available = None

        restrictions: List[str] = []
        is_ended = bool(item.get("itemEndDate") and str(item.get("itemEndDate")) < time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())) or "ENDED" in estimated_avail_status
        is_out_of_stock = (quantity_available is not None and quantity_available <= 0) or "OUT_OF_STOCK" in estimated_avail_status

        if is_ended:
            availability_status = AvailabilityStatus.ENDED.value
            restrictions.append("Listing has ended on eBay.")
        elif is_out_of_stock:
            availability_status = AvailabilityStatus.OUT_OF_STOCK.value
            restrictions.append("Item is currently out of stock.")
        else:
            availability_status = AvailabilityStatus.AVAILABLE.value

        action_caps: Dict[str, ActionOptionCapability] = {}
        eligible_actions: List[str] = []

        is_item_buyable = availability_status == AvailabilityStatus.AVAILABLE

        # FIXED_PRICE
        if "FIXED_PRICE" in buying_options:
            if is_item_buyable:
                action_caps[BuyerActionType.FIXED_PRICE_BUY.value] = ActionOptionCapability(
                    action_type=BuyerActionType.FIXED_PRICE_BUY.value,
                    is_eligible=True,
                    execution_method=ExecutionMethod.SAFE_UI_NAVIGATION.value if has_mobile_vision else ExecutionMethod.OFFICIAL_HANDOFF.value,
                    required_oauth_scope=None,
                    authorization_state="NOT_REQUIRED",
                    button_label="Buy It Now",
                    target_url=handoff_url,
                )
                eligible_actions.append(BuyerActionType.FIXED_PRICE_BUY.value)
                action_caps[BuyerActionType.ADD_TO_CART.value] = ActionOptionCapability(
                    action_type=BuyerActionType.ADD_TO_CART.value,
                    is_eligible=True,
                    execution_method=ExecutionMethod.SAFE_UI_NAVIGATION.value if has_mobile_vision else ExecutionMethod.OFFICIAL_HANDOFF.value,
                    required_oauth_scope=None,
                    authorization_state="NOT_REQUIRED",
                    button_label="Add to cart",
                    target_url=handoff_url,
                )
                eligible_actions.append(BuyerActionType.ADD_TO_CART.value)
            else:
                action_caps[BuyerActionType.FIXED_PRICE_BUY.value] = ActionOptionCapability(
                    action_type=BuyerActionType.FIXED_PRICE_BUY.value,
                    is_eligible=False,
                    execution_method=ExecutionMethod.UNSUPPORTED.value,
                    restriction_reason="Item unavailable for purchase.",
                    button_label="Buy It Now (Unavailable)",
                    target_url=handoff_url,
                )

        # AUCTION
        if "AUCTION" in buying_options:
            if is_item_buyable:
                action_caps[BuyerActionType.AUCTION_BID.value] = ActionOptionCapability(
                    action_type=BuyerActionType.AUCTION_BID.value,
                    is_eligible=True,
                    execution_method=ExecutionMethod.SAFE_UI_NAVIGATION.value if has_mobile_vision else ExecutionMethod.OFFICIAL_HANDOFF.value,
                    required_oauth_scope=None,
                    authorization_state="NOT_REQUIRED",
                    button_label="Place bid",
                    target_url=handoff_url,
                )
                eligible_actions.append(BuyerActionType.AUCTION_BID.value)
            else:
                action_caps[BuyerActionType.AUCTION_BID.value] = ActionOptionCapability(
                    action_type=BuyerActionType.AUCTION_BID.value,
                    is_eligible=False,
                    execution_method=ExecutionMethod.UNSUPPORTED.value,
                    restriction_reason="Auction has ended or is unavailable.",
                    button_label="Place bid (Ended)",
                    target_url=handoff_url,
                )

        # BEST_OFFER
        if "BEST_OFFER" in buying_options:
            has_offer_scope = "https://api.ebay.com/oauth/api_scope/buy.offer" in user_scopes
            if is_item_buyable:
                action_caps[BuyerActionType.MAKE_BEST_OFFER.value] = ActionOptionCapability(
                    action_type=BuyerActionType.MAKE_BEST_OFFER.value,
                    is_eligible=True,
                    execution_method=ExecutionMethod.SAFE_UI_NAVIGATION.value if has_mobile_vision else ExecutionMethod.OFFICIAL_HANDOFF.value,
                    required_oauth_scope="https://api.ebay.com/oauth/api_scope/buy.offer",
                    authorization_state="AUTHORIZED" if has_offer_scope else "NOT_REQUIRED",
                    button_label="Make Offer",
                    target_url=handoff_url,
                )
                eligible_actions.append(BuyerActionType.MAKE_BEST_OFFER.value)
            else:
                action_caps[BuyerActionType.MAKE_BEST_OFFER.value] = ActionOptionCapability(
                    action_type=BuyerActionType.MAKE_BEST_OFFER.value,
                    is_eligible=False,
                    execution_method=ExecutionMethod.UNSUPPORTED.value,
                    restriction_reason="Item not accepting offers.",
                    button_label="Make Offer (Unavailable)",
                    target_url=handoff_url,
                )

        # CLASSIFIED_AD
        if "CLASSIFIED_AD" in buying_options:
            action_caps[BuyerActionType.CLASSIFIED_INQUIRY.value] = ActionOptionCapability(
                action_type=BuyerActionType.CLASSIFIED_INQUIRY.value,
                is_eligible=True,
                execution_method=ExecutionMethod.OFFICIAL_HANDOFF.value,
                button_label="Contact Seller (Classified)",
                target_url=handoff_url,
            )
            eligible_actions.append(BuyerActionType.CLASSIFIED_INQUIRY.value)

        # Universal actions
        action_caps[BuyerActionType.ADD_TO_WATCHLIST.value] = ActionOptionCapability(
            action_type=BuyerActionType.ADD_TO_WATCHLIST.value,
            is_eligible=True,
            execution_method=ExecutionMethod.NATIVE_AUTHORIZED.value if "https://api.ebay.com/oauth/api_scope/buy.watchlist" in user_scopes else ExecutionMethod.OFFICIAL_HANDOFF.value,
            required_oauth_scope="https://api.ebay.com/oauth/api_scope/buy.watchlist",
            authorization_state="AUTHORIZED" if "https://api.ebay.com/oauth/api_scope/buy.watchlist" in user_scopes else "UNAUTHORIZED",
            button_label="Add to Watchlist",
            target_url=handoff_url,
        )
        eligible_actions.append(BuyerActionType.ADD_TO_WATCHLIST.value)

        action_caps[BuyerActionType.CONTACT_SELLER.value] = ActionOptionCapability(
            action_type=BuyerActionType.CONTACT_SELLER.value,
            is_eligible=True,
            execution_method=ExecutionMethod.OFFICIAL_HANDOFF.value,
            button_label="Contact Seller",
            target_url=f"https://contact.ebay.com/ws/eBayISAPI.dll?ShowContactSeller&item={legacy_id}" if legacy_id else handoff_url,
        )
        eligible_actions.append(BuyerActionType.CONTACT_SELLER.value)

        return BuyerActionCapability(
            item_id=item_id,
            item_group_id=group_id,
            legacy_listing_id=legacy_id,
            child_variation_id=child_var_id,
            marketplace_id=marketplace,
            buying_options=buying_options,
            availability_status=availability_status,
            eligible_user_actions=eligible_actions,
            action_capabilities=action_caps,
            supported_official_api_operation="Browse API / GraphQL Orders (Read-Only)",
            required_oauth_scope="buy.order.readonly" if "https://api.ebay.com/oauth/api_scope/buy.order.readonly" in user_scopes else None,
            authorization_state="AUTHORIZED" if "https://api.ebay.com/oauth/api_scope/buy.order.readonly" in user_scopes else "UNVERIFIED",
            execution_method=ExecutionMethod.SAFE_UI_NAVIGATION.value if has_mobile_vision else ExecutionMethod.OFFICIAL_HANDOFF.value,
            handoff_url=handoff_url,
            explanation_of_restrictions=restrictions,
            quantity_available=quantity_available,
            current_price=current_price,
            currency=currency,
            seller_username=seller_username,
        )
