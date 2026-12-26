"""Legacy detail interface sharing Browse context, cache and error behavior."""
from backend.ebay.browse_client import BrowseClient


class ItemDetailsClient:
    get_item = BrowseClient.get_item
    get_item_group = BrowseClient.get_items_by_item_group
