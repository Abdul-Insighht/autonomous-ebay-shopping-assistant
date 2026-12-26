from typing import Any, Dict, List, Optional
from artemis.core.logger import get_logger

logger = get_logger("mobile_executor")

class MobileExecutor:
    """Dispatches physical device operations to active mobile sessions."""

    @classmethod
    async def execute_filter_engine(cls, session: Any, constraints: Dict[str, Any]) -> Dict[str, Any]:
        """Navigates and applies all filters on physical phone screen."""
        return await session.apply_all_filters_on_phone(constraints)

    @classmethod
    async def execute_open_item(cls, session: Any, item_id: str, web_url: Optional[str] = None) -> bool:
        """Launches target product screen via deep link."""
        return await session.launch_item_on_phone(item_id, web_url)

    @classmethod
    async def execute_select_variant(cls, session: Any, variant_type: str, variant_value: str) -> bool:
        """Selects variant option chip on device."""
        return await session.select_variant_on_phone(variant_type, variant_value)

    @classmethod
    async def execute_set_quantity(cls, session: Any, quantity: int) -> bool:
        """Sets quantity dropdown on device."""
        return await session.set_quantity_on_phone(quantity)

    @classmethod
    async def execute_add_to_cart(cls, session: Any, item_id: Optional[str] = None) -> bool:
        """Taps Add to Cart button on device."""
        return await session.add_to_cart_on_phone(item_id)

    @classmethod
    async def execute_buy_now(cls, session: Any, item_id: Optional[str] = None) -> bool:
        """Taps Buy It Now button on device."""
        return await session.buy_it_now_on_phone(item_id)

    @classmethod
    async def execute_open_buying_options(cls, session: Any) -> bool:
        """Taps Buying options button on device."""
        return await session.open_buying_options_on_phone()

    @classmethod
    async def execute_watchlist(cls, session: Any) -> bool:
        """Taps Watchlist button on device."""
        return await session.add_to_watchlist_on_phone()

    @classmethod
    async def execute_make_offer(cls, session: Any, offer_amount: Optional[float] = None) -> Dict[str, Any]:
        """Taps Make offer button on device."""
        return await session.make_offer_on_phone(offer_amount)

    @classmethod
    async def execute_handle_dialog(cls, session: Any, action: str = "ok") -> Dict[str, Any]:
        """Taps OK or Cancel on open modal dialog."""
        return await session.tap_modal_button(action)
