"""
Fail-closed guard for deprecated/removed eBay Browse Shopping Cart API.

Official eBay API status:
- The Browse API `/buy/browse/v1/shopping_cart` resource (`getShoppingCart`,
  `addItem`, `updateQuantity`, `removeItem`) was REMOVED in Browse API v1.18.3
  on March 17, 2023.
- Do not attempt live calls to `/buy/browse/v1/shopping_cart` or fabricate
  in-memory cart prices/titles as if they represented an eBay-native cart.
- Assistant shortlists / bags belong in explicit local session state and
  mobile UI handoff, completely separate from eBay-native cart state.
"""

from typing import Any, Dict

from artemis.core.logger import get_logger

logger = get_logger("cart_client")

REMOVED_CART_API_VERSION = "1.18.3"
REMOVED_CART_API_DATE = "2023-03-17"
REMOVED_CART_API_NOTICE = (
    "eBay Browse Shopping Cart API (/buy/browse/v1/shopping_cart) was removed "
    f"in Browse API v{REMOVED_CART_API_VERSION} ({REMOVED_CART_API_DATE}) and cannot "
    "be used for eBay-native cart synchronization."
)


class CartClient:
    """Explicitly disabled guard for the removed eBay Browse Shopping Cart API."""

    BASE_URL = "https://api.ebay.com/buy/browse/v1/shopping_cart"
    SUPPORTED = False

    @classmethod
    def _unsupported_response(cls, action: str, **extra: Any) -> Dict[str, Any]:
        logger.warning(f"Blocked call to removed Browse Shopping Cart API during '{action}'.")
        payload: Dict[str, Any] = {
            "status": "UNSUPPORTED",
            "supported": False,
            "ebay_cart_synced": False,
            "action": action,
            "error": REMOVED_CART_API_NOTICE,
            "removed_in_version": REMOVED_CART_API_VERSION,
            "removed_date": REMOVED_CART_API_DATE,
            "cartItems": [],
        }
        payload.update(extra)
        return payload

    @classmethod
    async def get_cart(cls) -> Dict[str, Any]:
        """Return explicit unsupported status for removed Browse getShoppingCart."""
        return cls._unsupported_response("get_cart")

    @classmethod
    async def add_item(cls, item_id: str, quantity: int = 1) -> Dict[str, Any]:
        """Return explicit unsupported status without fabricating item price or cart state."""
        return cls._unsupported_response("add_item", item_id=item_id, requested_quantity=quantity)

    @classmethod
    async def update_item_quantity(cls, line_item_id: str, quantity: int) -> Dict[str, Any]:
        """Return explicit unsupported status for removed Browse updateQuantity."""
        return cls._unsupported_response("update_item_quantity", line_item_id=line_item_id, requested_quantity=quantity)

    @classmethod
    async def remove_item(cls, line_item_id: str) -> Dict[str, Any]:
        """Return explicit unsupported status for removed Browse removeItem."""
        return cls._unsupported_response("remove_item", line_item_id=line_item_id)
