"""
Official Machine-Readable eBay API Endpoint Registry.

Documents and organizes eBay API endpoints across:
- Buy APIs (Browse, Deal, Marketing, Feed, Offer, Order, Marketplace Insights)
- Commerce APIs (Taxonomy, Catalog, Charity, Identity, Media, Notification, Translation)
- Sell & Developer APIs

Provides structured metadata: HTTP method, path, OAuth scope, access tier,
parameters (required & optional), documentation URLs, and filter capability mappings.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set


class ApiFamily(str, Enum):
    BUY_BROWSE = "buy_browse"
    BUY_DEAL = "buy_deal"
    BUY_MARKETING = "buy_marketing"
    BUY_FEED = "buy_feed"
    BUY_OFFER = "buy_offer"
    BUY_ORDER = "buy_order"
    BUY_MARKETPLACE_INSIGHTS = "buy_marketplace_insights"
    COMMERCE_TAXONOMY = "commerce_taxonomy"
    COMMERCE_CATALOG = "commerce_catalog"
    COMMERCE_CHARITY = "commerce_charity"
    COMMERCE_IDENTITY = "commerce_identity"
    COMMERCE_MEDIA = "commerce_media"
    COMMERCE_NOTIFICATION = "commerce_notification"
    COMMERCE_TRANSLATION = "commerce_translation"
    DEVELOPER = "developer"


class AccessTier(str, Enum):
    PUBLIC = "public"
    APPLICATION = "application"
    USER = "user"
    RESTRICTED = "restricted"
    LIMITED_RELEASE = "limited_release"


@dataclass
class ApiEndpoint:
    """Represents a documented eBay API endpoint."""
    operation_id: str
    family: ApiFamily
    method: str
    path: str
    summary: str
    oauth_scope: str
    access_tier: AccessTier
    required_params: List[str] = field(default_factory=list)
    optional_params: List[str] = field(default_factory=list)
    supported_marketplaces: List[str] = field(default_factory=lambda: ["EBAY_US", "EBAY_GB", "EBAY_DE", "EBAY_AU", "EBAY_CA"])
    filter_capabilities: List[str] = field(default_factory=list)
    doc_url: str = ""
    deprecated_or_removed: bool = False
    removal_notice: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "family": self.family.value,
            "method": self.method,
            "path": self.path,
            "summary": self.summary,
            "oauth_scope": self.oauth_scope,
            "access_tier": self.access_tier.value,
            "required_params": self.required_params,
            "optional_params": self.optional_params,
            "supported_marketplaces": self.supported_marketplaces,
            "filter_capabilities": self.filter_capabilities,
            "doc_url": self.doc_url,
            "deprecated_or_removed": self.deprecated_or_removed,
            "removal_notice": self.removal_notice,
        }


class EbayEndpointRegistry:
    """
    Registry of documented eBay API endpoints.
    Allows conversational shopping agents to query supported capabilities,
    validate endpoint accessibility, and route search/filter operations.
    """

    ENDPOINTS: Dict[str, ApiEndpoint] = {
        # =====================================================================
        # 1. BROWSE API (Base URL: https://api.ebay.com/buy/browse/v1)
        # =====================================================================
        "browse_search": ApiEndpoint(
            operation_id="browse_search",
            family=ApiFamily.BUY_BROWSE,
            method="GET",
            path="/buy/browse/v1/item_summary/search",
            summary="Search listings by keyword, category, field filters, aspects, sort, and pagination",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=[],  # q or category_ids required
            optional_params=[
                "q", "category_ids", "filter", "aspect_filter", "sort",
                "limit", "offset", "fieldgroups", "compatibility_filter",
                "epid", "gtin", "charity_ids", "auto_correct"
            ],
            filter_capabilities=[
                "field_filters", "aspect_filters", "category_refinements",
                "aspect_refinements", "condition_refinements", "buying_option_refinements",
                "sort_params", "fitment_compatibility", "pagination"
            ],
            doc_url="https://developer.ebay.com/api-docs/buy/browse/resources/item_summary/methods/search"
        ),
        "browse_search_by_image": ApiEndpoint(
            operation_id="browse_search_by_image",
            family=ApiFamily.BUY_BROWSE,
            method="POST",
            path="/buy/browse/v1/item_summary/search_by_image",
            summary="Search listings using an uploaded image payload",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["image"],
            optional_params=["category_ids", "filter", "sort", "limit", "offset", "aspect_filter"],
            filter_capabilities=["image_search", "field_filters", "category_refinements"],
            doc_url="https://developer.ebay.com/api-docs/buy/browse/resources/item_summary/methods/searchByImage"
        ),
        "browse_get_item": ApiEndpoint(
            operation_id="browse_get_item",
            family=ApiFamily.BUY_BROWSE,
            method="GET",
            path="/buy/browse/v1/item/{item_id}",
            summary="Retrieve detailed item information, item specifics, seller policies, and return terms",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["item_id"],
            optional_params=["fieldgroups"],
            filter_capabilities=["item_specifics_validation", "return_terms", "seller_detail"],
            doc_url="https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/getItem"
        ),
        "browse_get_item_by_legacy_id": ApiEndpoint(
            operation_id="browse_get_item_by_legacy_id",
            family=ApiFamily.BUY_BROWSE,
            method="GET",
            path="/buy/browse/v1/item/get_item_by_legacy_id",
            summary="Retrieve detailed item information using legacy eBay item ID",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["legacy_item_id"],
            optional_params=["fieldgroups"],
            filter_capabilities=["legacy_resolution"],
            doc_url="https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/getItemByLegacyId"
        ),
        "browse_get_items_by_item_group": ApiEndpoint(
            operation_id="browse_get_items_by_item_group",
            family=ApiFamily.BUY_BROWSE,
            method="GET",
            path="/buy/browse/v1/item/get_items_by_item_group",
            summary="Retrieve item variations within a multi-variation listing group",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["item_group_id"],
            optional_params=[],
            filter_capabilities=["multi_variation_selection", "color_storage_variants"],
            doc_url="https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/getItemsByItemGroup"
        ),
        "browse_check_compatibility": ApiEndpoint(
            operation_id="browse_check_compatibility",
            family=ApiFamily.BUY_BROWSE,
            method="POST",
            path="/buy/browse/v1/item/{item_id}/check_compatibility",
            summary="Check whether an automotive or consumer part is compatible with specific vehicle MMY criteria",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["item_id", "compatibilityProperties"],
            optional_params=[],
            filter_capabilities=["fitment_compatibility", "vehicle_mmy"],
            doc_url="https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/checkCompatibility"
        ),
        "browse_get_compatibility": ApiEndpoint(
            operation_id="browse_get_compatibility",
            family=ApiFamily.BUY_BROWSE,
            method="GET",
            path="/buy/browse/v1/item/{item_id}/get_compatibility",
            summary="Retrieve compatible vehicle and product specifications for a listing",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["item_id"],
            optional_params=[],
            filter_capabilities=["fitment_compatibility"],
            doc_url="https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/checkCompatibility"
        ),
        "browse_get_items": ApiEndpoint(
            operation_id="browse_get_items",
            family=ApiFamily.BUY_BROWSE,
            method="GET",
            path="/buy/browse/v1/item",
            summary="Retrieve details about specific items or item groups in bulk (Limited Release)",
            oauth_scope="https://api.ebay.com/oauth/api_scope/buy.item.bulk",
            access_tier=AccessTier.LIMITED_RELEASE,
            required_params=[],  # either item_ids or item_group_ids required
            optional_params=["item_ids", "item_group_ids", "quantity_for_shipping_estimate"],
            filter_capabilities=["bulk_item_retrieval", "shipping_estimation"],
            doc_url="https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/getItems"
        ),

        # Removed Browse Shopping Cart Endpoints (retained in catalog as inactive historical reference)
        "browse_get_cart": ApiEndpoint(
            operation_id="browse_get_cart",
            family=ApiFamily.BUY_BROWSE,
            method="GET",
            path="/buy/browse/v1/shopping_cart",
            summary="[REMOVED v1.18.3] Retrieve contents of user shopping cart",
            oauth_scope="https://api.ebay.com/oauth/api_scope/buy.cart",
            access_tier=AccessTier.RESTRICTED,
            required_params=[],
            optional_params=[],
            filter_capabilities=[],
            doc_url="https://developer.ebay.com/api-docs/buy/browse/resources/shopping_cart/methods/getShoppingCart",
            deprecated_or_removed=True,
            removal_notice="Removed in Browse API v1.18.3 (2023-03-17); do not invoke in production.",
        ),
        "browse_add_cart_item": ApiEndpoint(
            operation_id="browse_add_cart_item",
            family=ApiFamily.BUY_BROWSE,
            method="POST",
            path="/buy/browse/v1/shopping_cart/line_item",
            summary="[REMOVED v1.18.3] Add listing item to user shopping cart",
            oauth_scope="https://api.ebay.com/oauth/api_scope/buy.cart",
            access_tier=AccessTier.RESTRICTED,
            required_params=["itemId", "quantity"],
            optional_params=[],
            filter_capabilities=[],
            doc_url="https://developer.ebay.com/api-docs/buy/browse/resources/shopping_cart/methods/addItem",
            deprecated_or_removed=True,
            removal_notice="Removed in Browse API v1.18.3 (2023-03-17); do not invoke in production.",
        ),

        # =====================================================================
        # 2. COMMERCE TAXONOMY API (Base URL: https://api.ebay.com/commerce/taxonomy/v1)
        # =====================================================================
        "taxonomy_get_default_category_tree_id": ApiEndpoint(
            operation_id="taxonomy_get_default_category_tree_id",
            family=ApiFamily.COMMERCE_TAXONOMY,
            method="GET",
            path="/commerce/taxonomy/v1/get_default_category_tree_id",
            summary="Retrieve default category tree ID for a marketplace",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["marketplace_id"],
            optional_params=[],
            filter_capabilities=["tree_discovery"],
            doc_url="https://developer.ebay.com/api-docs/commerce/taxonomy/resources/category_tree/methods/getDefaultCategoryTreeId"
        ),
        "taxonomy_get_category_tree": ApiEndpoint(
            operation_id="taxonomy_get_category_tree",
            family=ApiFamily.COMMERCE_TAXONOMY,
            method="GET",
            path="/commerce/taxonomy/v1/category_tree/{category_tree_id}",
            summary="Retrieve full hierarchical category tree for a marketplace",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["category_tree_id"],
            optional_params=[],
            filter_capabilities=["tree_hierarchy", "category_refinements"],
            doc_url="https://developer.ebay.com/api-docs/commerce/taxonomy/resources/category_tree/methods/getCategoryTree"
        ),
        "taxonomy_get_category_subtree": ApiEndpoint(
            operation_id="taxonomy_get_category_subtree",
            family=ApiFamily.COMMERCE_TAXONOMY,
            method="GET",
            path="/commerce/taxonomy/v1/category_tree/{category_tree_id}/get_category_subtree",
            summary="Retrieve branch category subtree and its descendant categories",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["category_tree_id", "category_id"],
            optional_params=[],
            filter_capabilities=["category_branching"],
            doc_url="https://developer.ebay.com/api-docs/commerce/taxonomy/resources/category_tree/methods/getCategorySubtree"
        ),
        "taxonomy_get_category_suggestions": ApiEndpoint(
            operation_id="taxonomy_get_category_suggestions",
            family=ApiFamily.COMMERCE_TAXONOMY,
            method="GET",
            path="/commerce/taxonomy/v1/category_tree/{category_tree_id}/get_category_suggestions",
            summary="Suggest relevant leaf categories for conversational search query phrases",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["category_tree_id", "q"],
            optional_params=[],
            filter_capabilities=["query_to_leaf_resolution"],
            doc_url="https://developer.ebay.com/api-docs/commerce/taxonomy/resources/category_tree/methods/getCategorySuggestions"
        ),
        "taxonomy_get_item_aspects_for_category": ApiEndpoint(
            operation_id="taxonomy_get_item_aspects_for_category",
            family=ApiFamily.COMMERCE_TAXONOMY,
            method="GET",
            path="/commerce/taxonomy/v1/category_tree/{category_tree_id}/get_item_aspects_for_category",
            summary="Discover official category item aspects, allowed values, cardinality, and constraints",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["category_tree_id", "category_id"],
            optional_params=[],
            filter_capabilities=["aspect_discovery", "aspect_validation", "enum_values"],
            doc_url="https://developer.ebay.com/api-docs/commerce/taxonomy/resources/category_tree/methods/getItemAspectsForCategory"
        ),
        "taxonomy_fetch_item_aspects": ApiEndpoint(
            operation_id="taxonomy_fetch_item_aspects",
            family=ApiFamily.COMMERCE_TAXONOMY,
            method="GET",
            path="/commerce/taxonomy/v1/category_tree/{category_tree_id}/fetch_item_aspects",
            summary="Bulk download complete category tree aspect dataset for offline indexing and caching",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["category_tree_id"],
            optional_params=[],
            filter_capabilities=["bulk_aspect_caching"],
            doc_url="https://developer.ebay.com/api-docs/commerce/taxonomy/resources/category_tree/methods/fetchItemAspects"
        ),
        "taxonomy_get_compatibility_properties": ApiEndpoint(
            operation_id="taxonomy_get_compatibility_properties",
            family=ApiFamily.COMMERCE_TAXONOMY,
            method="GET",
            path="/commerce/taxonomy/v1/category_tree/{category_tree_id}/get_compatibility_properties",
            summary="Discover compatibility property names (Make, Model, Year, Trim, Engine) for category",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["category_tree_id", "category_id"],
            optional_params=[],
            filter_capabilities=["fitment_compatibility_properties"],
            doc_url="https://developer.ebay.com/api-docs/commerce/taxonomy/resources/category_tree/methods/getCompatibilityProperties"
        ),
        "taxonomy_get_compatibility_property_values": ApiEndpoint(
            operation_id="taxonomy_get_compatibility_property_values",
            family=ApiFamily.COMMERCE_TAXONOMY,
            method="GET",
            path="/commerce/taxonomy/v1/category_tree/{category_tree_id}/get_compatibility_property_values",
            summary="Retrieve permitted compatibility values for automotive fitment properties",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["category_tree_id", "category_id", "compatibility_property"],
            optional_params=[],
            filter_capabilities=["fitment_compatibility_values"],
            doc_url="https://developer.ebay.com/api-docs/commerce/taxonomy/resources/category_tree/methods/getCompatibilityPropertyValues"
        ),
        "taxonomy_get_expired_categories": ApiEndpoint(
            operation_id="taxonomy_get_expired_categories",
            family=ApiFamily.COMMERCE_TAXONOMY,
            method="GET",
            path="/commerce/taxonomy/v1/category_tree/{category_tree_id}/get_expired_categories",
            summary="Identify deprecated or relocated categories to maintain fresh category trees",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["category_tree_id"],
            optional_params=[],
            filter_capabilities=["category_maintenance"],
            doc_url="https://developer.ebay.com/api-docs/commerce/taxonomy/resources/category_tree/methods/getExpiredCategories"
        ),

        # =====================================================================
        # 3. OTHER BUY APIS (Deal, Marketing, Feed, Offer, Order, Insights)
        # =====================================================================
        "deal_get_deals": ApiEndpoint(
            operation_id="deal_get_deals",
            family=ApiFamily.BUY_DEAL,
            method="GET",
            path="/buy/deal/v1/deal_item",
            summary="Retrieve featured eBay deals and clearance promotions",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=[],
            optional_params=["category_ids", "delivery_country", "limit", "offset"],
            filter_capabilities=["deals_savings"],
            doc_url="https://developer.ebay.com/api-docs/buy/deal/resources/deal_item/methods/getDealItems"
        ),
        "marketing_get_merchandised_products": ApiEndpoint(
            operation_id="marketing_get_merchandised_products",
            family=ApiFamily.BUY_MARKETING,
            method="GET",
            path="/buy/marketing/v1/merchandised_product",
            summary="Retrieve product recommendations, popular listings, and related items",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["category_id"],
            optional_params=["metric_name"],
            filter_capabilities=["recommendations"],
            doc_url="https://developer.ebay.com/api-docs/buy/marketing/resources/merchandised_product/methods/getMerchandisedProducts"
        ),
        "feed_get_item_feed": ApiEndpoint(
            operation_id="feed_get_item_feed",
            family=ApiFamily.BUY_FEED,
            method="GET",
            path="/buy/feed/v1/item_feed",
            summary="Download curated bulk item feed files for catalog synchronization",
            oauth_scope="https://api.ebay.com/oauth/api_scope/buy.item.feed",
            access_tier=AccessTier.APPLICATION,
            required_params=["feed_scope", "category_id", "date"],
            optional_params=[],
            filter_capabilities=["bulk_data_feed"],
            doc_url="https://developer.ebay.com/api-docs/buy/feed/resources/item_feed/methods/getItemFeed"
        ),
        "offer_place_proxy_bid": ApiEndpoint(
            operation_id="offer_place_proxy_bid",
            family=ApiFamily.BUY_OFFER,
            method="POST",
            path="/buy/offer/v1/bidding/{item_id}/place_proxy_bid",
            summary="Place proxy bid on an auction listing on behalf of buyer",
            oauth_scope="https://api.ebay.com/oauth/api_scope/buy.offer.auction",
            access_tier=AccessTier.USER,
            required_params=["item_id", "maxAmount"],
            optional_params=[],
            filter_capabilities=["auction_bidding"],
            doc_url="https://developer.ebay.com/api-docs/buy/offer/resources/bidding/methods/placeProxyBid"
        ),
        "order_get_purchase_order": ApiEndpoint(
            operation_id="order_get_purchase_order",
            family=ApiFamily.BUY_ORDER,
            method="GET",
            path="/buy/order/v1/purchase_order/{purchase_order_id}",
            summary="Retrieve purchase order status, tracking, and line items",
            oauth_scope="https://api.ebay.com/oauth/api_scope/buy.order.readonly",
            access_tier=AccessTier.USER,
            required_params=["purchase_order_id"],
            optional_params=[],
            filter_capabilities=["order_tracking"],
            doc_url="https://developer.ebay.com/api-docs/buy/order/resources/purchase_order/methods/getPurchaseOrder"
        ),
        "marketplace_insights_get_item_sales": ApiEndpoint(
            operation_id="marketplace_insights_get_item_sales",
            family=ApiFamily.BUY_MARKETPLACE_INSIGHTS,
            method="GET",
            path="/buy/marketplace_insights/v1/item_sales/search",
            summary="Historical sales information and sold listing prices (restricted access)",
            oauth_scope="https://api.ebay.com/oauth/api_scope/buy.marketplace.insights",
            access_tier=AccessTier.RESTRICTED,
            required_params=["q"],
            optional_params=["category_ids", "filter", "sort", "limit"],
            filter_capabilities=["sold_items", "completed_items", "market_price_history"],
            doc_url="https://developer.ebay.com/api-docs/buy/marketplace_insights/overview.html"
        ),

        # =====================================================================
        # 4. COMMERCE IDENTITY & CATALOG APIS
        # =====================================================================
        "identity_get_user": ApiEndpoint(
            operation_id="identity_get_user",
            family=ApiFamily.COMMERCE_IDENTITY,
            method="GET",
            path="/commerce/identity/v1/user/",
            summary="Retrieve authenticated eBay buyer account identity details",
            oauth_scope="https://api.ebay.com/oauth/api_scope/commerce.identity.readonly",
            access_tier=AccessTier.USER,
            required_params=[],
            optional_params=[],
            filter_capabilities=["user_identity"],
            doc_url="https://developer.ebay.com/api-docs/commerce/identity/resources/user/methods/getUser"
        ),
        "catalog_search": ApiEndpoint(
            operation_id="catalog_search",
            family=ApiFamily.COMMERCE_CATALOG,
            method="GET",
            path="/commerce/catalog/v1_beta/product_summary/search",
            summary="Search eBay product catalog by GTIN, MPN, Brand, or keywords",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=[],
            optional_params=["q", "gtin", "mpn", "brand", "category_ids", "limit"],
            filter_capabilities=["catalog_products", "gtin_lookup"],
            doc_url="https://developer.ebay.com/api-docs/commerce/catalog/resources/product_summary/methods/search"
        ),
        "catalog_get_product": ApiEndpoint(
            operation_id="catalog_get_product",
            family=ApiFamily.COMMERCE_CATALOG,
            method="GET",
            path="/commerce/catalog/v1_beta/product/{epid}",
            summary="Retrieve detailed canonical product definition by eBay Product ID (ePID)",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["epid"],
            optional_params=[],
            filter_capabilities=["canonical_aspects", "catalog_metadata", "gtin_lookup"],
            doc_url="https://developer.ebay.com/api-docs/commerce/catalog/resources/product/methods/getProduct"
        ),
        "charity_get_charity_org": ApiEndpoint(
            operation_id="charity_get_charity_org",
            family=ApiFamily.COMMERCE_CHARITY,
            method="GET",
            path="/commerce/charity/v1/charity_org/{charity_org_id}",
            summary="Retrieve details of an eBay for Charity recognized organization",
            oauth_scope="https://api.ebay.com/oauth/api_scope",
            access_tier=AccessTier.APPLICATION,
            required_params=["charity_org_id"],
            optional_params=[],
            filter_capabilities=["charity_details"],
            doc_url="https://developer.ebay.com/api-docs/commerce/charity/resources/charity_org/methods/getCharityOrg"
        ),
    }

    # -------------------------------------------------------------------------
    # Registry Query Methods
    # -------------------------------------------------------------------------

    @classmethod
    def get_endpoint(cls, operation_id: str) -> Optional[ApiEndpoint]:
        """Look up an endpoint by unique operation_id."""
        return cls.ENDPOINTS.get(operation_id)

    @classmethod
    def list_endpoints_by_family(cls, family: ApiFamily) -> List[ApiEndpoint]:
        """List all registered endpoints belonging to a given API family."""
        return [ep for ep in cls.ENDPOINTS.values() if ep.family == family]

    @classmethod
    def list_endpoints_by_access_tier(cls, tier: AccessTier) -> List[ApiEndpoint]:
        """List all endpoints filtered by their access tier."""
        return [ep for ep in cls.ENDPOINTS.values() if ep.access_tier == tier]

    @classmethod
    def search_endpoints(cls, keyword: str) -> List[ApiEndpoint]:
        """Search endpoints matching keyword in path, summary, or operation_id."""
        kw = keyword.lower()
        return [
            ep for ep in cls.ENDPOINTS.values()
            if kw in ep.operation_id.lower() or kw in ep.path.lower() or kw in ep.summary.lower()
        ]

    @classmethod
    def get_endpoints_for_filter_capability(cls, capability_name: str) -> List[ApiEndpoint]:
        """Find endpoints capable of executing or discovering a given filter type."""
        cap = capability_name.lower()
        return [
            ep for ep in cls.ENDPOINTS.values()
            if any(cap in fc.lower() for fc in ep.filter_capabilities)
        ]

    @classmethod
    def export_inventory(cls) -> List[Dict[str, Any]]:
        """Export all registered endpoints as a structured dictionary list."""
        return [ep.to_dict() for ep in cls.ENDPOINTS.values()]

    @classmethod
    def verify_endpoint_support(cls, method: str, path_pattern: str) -> bool:
        """Verify if a specific HTTP method and path pattern is actively supported."""
        m = method.upper()
        p = path_pattern.lower()
        return any(
            not ep.deprecated_or_removed
            and ep.method == m
            and (ep.path.lower() == p or p in ep.path.lower())
            for ep in cls.ENDPOINTS.values()
        )
