from enum import Enum
from typing import Any, Dict

class ExecutionChannel(str, Enum):
    API = "api"
    MOBILE_UI = "mobile_ui"
    HYBRID = "hybrid"

class AssistantAction(str, Enum):
    SEARCH = "search"
    OPEN_ITEM = "open_item"
    SELECT_VARIANT = "select_variant"
    SET_QUANTITY = "set_quantity"
    ADD_TO_CART = "add_to_cart"
    BUY_NOW = "buy_now"
    MAKE_OFFER = "make_offer"
    OPEN_BUYING_OPTIONS = "open_buying_options"
    ADD_TO_WATCHLIST = "add_to_watchlist"
    APPLY_FILTERS = "apply_filters"
    HANDLE_DIALOG = "handle_dialog"
    ADD_TO_INTERNAL_BAG = "add_to_internal_bag"
    VIEW_INTERNAL_BAG = "view_internal_bag"
    CLEAR_INTERNAL_BAG = "clear_internal_bag"
    PREPARE_BEST_OFFER = "prepare_best_offer"
    PREPARE_AUCTION_BID = "prepare_auction_bid"
    OPEN_EBAY_ACTION_HANDOFF = "open_ebay_action_handoff"
    GRAPHQL_WATCHLIST_MUTATION = "graphql_watchlist_mutation"
    GRAPHQL_OFFER_MUTATION = "graphql_offer_mutation"
    GET_WATCHLIST = "get_watchlist"
    GET_NEGOTIATION_HISTORY = "get_negotiation_history"

class ActionRegistry:
    """Registry of supported shopping actions and their execution channels."""

    ACTION_METADATA: Dict[AssistantAction, Dict[str, Any]] = {
        AssistantAction.SEARCH: {
            "channel": ExecutionChannel.HYBRID,
            "description": "Searches listings via API and deep-links on mobile app",
        },
        AssistantAction.OPEN_ITEM: {
            "channel": ExecutionChannel.HYBRID,
            "description": "Resolves item details and launches product screen on device",
        },
        AssistantAction.SELECT_VARIANT: {
            "channel": ExecutionChannel.MOBILE_UI,
            "description": "Selects product variation (Color, Size, RAM) on phone UI",
        },
        AssistantAction.SET_QUANTITY: {
            "channel": ExecutionChannel.MOBILE_UI,
            "description": "Adjusts purchase quantity dropdown/picker on phone UI",
        },
        AssistantAction.ADD_TO_CART: {
            "channel": ExecutionChannel.MOBILE_UI,
            "description": "Taps Add to Cart on physical screen",
        },
        AssistantAction.BUY_NOW: {
            "channel": ExecutionChannel.MOBILE_UI,
            "description": "Taps Buy It Now button on physical screen",
        },
        AssistantAction.MAKE_OFFER: {
            "channel": ExecutionChannel.MOBILE_UI,
            "description": "Taps Make offer button and opens offer submission on phone",
        },
        AssistantAction.HANDLE_DIALOG: {
            "channel": ExecutionChannel.MOBILE_UI,
            "description": "Handles modal dialogs, location, and sign-in prompts on phone",
        },
        AssistantAction.OPEN_BUYING_OPTIONS: {
            "channel": ExecutionChannel.MOBILE_UI,
            "description": "Taps Buying options button on physical screen",
        },
        AssistantAction.ADD_TO_WATCHLIST: {
            "channel": ExecutionChannel.HYBRID,
            "description": "Adds item to eBay Watchlist via Trading API or opens listing on phone",
        },
        AssistantAction.ADD_TO_INTERNAL_BAG: {
            "channel": ExecutionChannel.API,
            "description": "Stores selected item or variation in persistent internal shopping bag",
        },
        AssistantAction.VIEW_INTERNAL_BAG: {
            "channel": ExecutionChannel.API,
            "description": "Retrieves internal shopping bag contents and multi-currency subtotals",
        },
        AssistantAction.CLEAR_INTERNAL_BAG: {
            "channel": ExecutionChannel.API,
            "description": "Empties user internal shopping bag",
        },
        AssistantAction.PREPARE_BEST_OFFER: {
            "channel": ExecutionChannel.HYBRID,
            "description": "Prepares Best Offer with financial discount validation and official handoff",
        },
        AssistantAction.PREPARE_AUCTION_BID: {
            "channel": ExecutionChannel.HYBRID,
            "description": "Prepares auction proxy bid with Buy Offer API validation and official handoff",
        },
        AssistantAction.OPEN_EBAY_ACTION_HANDOFF: {
            "channel": ExecutionChannel.HYBRID,
            "description": "Opens verified official eBay web URL for restricted or web-only actions",
        },
        AssistantAction.GRAPHQL_WATCHLIST_MUTATION: {
            "channel": ExecutionChannel.API,
            "description": "Modern eBay GraphQL Watch List API mutations (addToWatchList, removeFromWatchList, removeAllFromWatchList)",
        },
        AssistantAction.GRAPHQL_OFFER_MUTATION: {
            "channel": ExecutionChannel.API,
            "description": "Modern eBay GraphQL Buyer Offer API mutations (makeOffer, acceptOffer, counterOffer, declineOffer)",
        },
        AssistantAction.GET_WATCHLIST: {
            "channel": ExecutionChannel.API,
            "description": "Queries user watchlist items via modern GraphQL userWatchList query",
        },
        AssistantAction.GET_NEGOTIATION_HISTORY: {
            "channel": ExecutionChannel.API,
            "description": "Queries buyer negotiation history via modern GraphQL buyerNegotiationHistory query",
        },
        AssistantAction.APPLY_FILTERS: {
            "channel": ExecutionChannel.MOBILE_UI,
            "description": "Navigates filter sheet, enters price inputs, toggles chips",
        },
    }

    @classmethod
    def get_channel(cls, action: AssistantAction) -> ExecutionChannel:
        meta = cls.ACTION_METADATA.get(action, {})
        return meta.get("channel", ExecutionChannel.MOBILE_UI)
