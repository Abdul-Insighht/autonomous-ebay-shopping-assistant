from typing import Any, Dict, List, Optional, Set
from enum import Enum


class FilterFamily(str, Enum):
    FIELD_FILTER = "field_filter"
    ASPECT_FILTER = "aspect_filter"
    SORT_PARAM = "sort_param"
    LOCAL_FILTER = "local_filter"
    MOBILE_UI = "mobile_ui"
    UNSUPPORTED = "unsupported"


class ConstraintCapability(str, Enum):
    NATIVE_API_FILTER = "NATIVE_API_FILTER"
    CATEGORY_ASPECT = "CATEGORY_ASPECT"
    ITEM_DETAIL_FIELD = "ITEM_DETAIL_FIELD"
    LOCAL_VERIFICATION = "LOCAL_VERIFICATION"
    UI_ONLY = "UI_ONLY"
    UNSUPPORTED = "UNSUPPORTED"


class FilterStatus(str, Enum):
    """Authoritative four operational statuses for conversational shopping search constraints."""
    NATIVE = "Native"
    DERIVED = "Derived"
    POST_FILTERED = "Post-filtered"
    UNSUPPORTED = "Unsupported"


class CapabilityRegistry:
    """
    Registry of eBay Browse API filter capabilities, category aspect constraints,
    sort mechanisms, and local fallback verification rules.

    All 29 documented Browse API field-filter names are represented here.
    Reference: https://developer.ebay.com/api-docs/buy/static/ref-buy-browse-filters.html
    """

    # ---------------------------------------------------------------------------
    # 1. Official Browse API Field Filters — 29 Documented Parameters
    #    (excludes deprecated guaranteedDeliveryInDays)
    # ---------------------------------------------------------------------------
    FIELD_FILTERS: Dict[str, Dict[str, Any]] = {
        # ---- Pricing ----
        "price": {
            "api_param": "filter",
            "syntax": "price:[{min}..{max}],priceCurrency:{currency}",
            "supports_min": True,
            "supports_max": True,
            "description": "Price range filter combined with currency.",
        },
        "price_currency": {
            "api_param": "filter",
            "syntax": "priceCurrency:{currency}",
            "description": "Currency code for the price filter (companion to price).",
        },
        # ---- Condition ----
        "condition": {
            "api_param": "filter",
            "syntax": "conditions:{{{codes}}}",
            "map": {
                "new": "1000",
                "open box": "1500",
                "certified refurbished": "2000",
                "excellent - refurbished": "2010",
                "very good - refurbished": "2020",
                "good - refurbished": "2030",
                "used": "3000",
                "pre-owned": "3000",
                "for parts or not working": "7000",
            },
            "description": "Item condition code filter.",
        },
        # ---- Buying Format ----
        "buying_option": {
            "api_param": "filter",
            "syntax": "buyingOptions:{{{option}}}",
            "allowed": {"FIXED_PRICE", "AUCTION", "BEST_OFFER", "CLASSIFIED"},
            "description": "Listing buying format filter.",
        },
        # ---- Auction ----
        "bid_count": {
            "api_param": "filter",
            "syntax": "bidCount:[{min}..{max}]",
            "supports_min": True,
            "supports_max": True,
            "description": "Auction bid count range filter.",
        },
        # ---- Charity ----
        "charity_only": {
            "api_param": "filter",
            "syntax": "charityOnly:true",
            "description": "Restrict results to charity listings.",
        },
        # ---- Delivery / Shipping ----
        "delivery": {
            "api_param": "filter",
            "syntax": "maxDeliveryCost:0",
            "free_shipping_param": "maxDeliveryCost:0",
            "description": "Free shipping filter (maxDeliveryCost:0).",
        },
        "delivery_country": {
            "api_param": "filter",
            "syntax": "deliveryCountry:{country_code}",
            "description": "Restrict results to listings that ship to the specified country.",
        },
        "delivery_options": {
            "api_param": "filter",
            "syntax": "deliveryOptions:{{{option}}}",
            "allowed": {"SHIP_TO_HOME", "FREE_PICKUP", "EXPRESS_DELIVERY"},
            "description": "Delivery option filter (ship to home, free pickup, express).",
        },
        "delivery_postal_code": {
            "api_param": "filter",
            "syntax": "deliveryPostalCode:{postal_code}",
            "description": "Restrict results to listings deliverable to specified postal code.",
        },
        # ---- Item Location ----
        "item_location": {
            "api_param": "filter",
            "syntax": "itemLocationCountry:{country}",
            "country_codes": {
                "us": "US", "united states": "US",
                "uk": "GB", "united kingdom": "GB",
                "ca": "CA", "canada": "CA",
                "de": "DE", "germany": "DE",
                "au": "AU", "australia": "AU",
                "fr": "FR", "france": "FR",
                "it": "IT", "italy": "IT",
                "es": "ES", "spain": "ES",
            },
            "description": "Restrict results by item physical location country.",
        },
        "item_location_region": {
            "api_param": "filter",
            "syntax": "itemLocationRegion:{region_code}",
            "description": "Restrict results by item physical location region/state.",
        },
        # ---- Date Filters ----
        "item_start_date": {
            "api_param": "filter",
            "syntax": "itemStartDate:[{from_date}]",
            "description": "Filter by listing start date (ISO 8601 date-time).",
        },
        "item_end_date": {
            "api_param": "filter",
            "syntax": "itemEndDate:[..{to_date}]",
            "description": "Filter by listing end date (ISO 8601 date-time).",
        },
        # ---- Pickup ----
        "pickup_country": {
            "api_param": "filter",
            "syntax": "pickupCountry:{country_code}",
            "description": "Restrict in-person pickup results to the specified country.",
        },
        "pickup_postal_code": {
            "api_param": "filter",
            "syntax": "pickupPostalCode:{postal_code}",
            "description": "Restrict in-person pickup results by postal code proximity.",
        },
        "pickup_radius": {
            "api_param": "filter",
            "syntax": "pickupRadius:{distance}",
            "description": "Maximum radius from the pickup postal code.",
        },
        "pickup_radius_unit": {
            "api_param": "filter",
            "syntax": "pickupRadiusUnit:{unit}",
            "allowed": {"MILE", "KILOMETER"},
            "description": "Distance unit for pickup radius (MILE or KILOMETER).",
        },
        # ---- Payment ----
        "payment_methods": {
            "api_param": "filter",
            "syntax": "paymentMethods:{{{method}}}",
            "allowed": {"PAYPAL", "CREDITCARD"},
            "description": "Payment method filter.",
        },
        # ---- Priority / Programs ----
        "priority_listing": {
            "api_param": "filter",
            "syntax": "priorityListing:true",
            "description": "Restrict to promoted (priority) listings only.",
        },
        "qualified_programs": {
            "api_param": "filter",
            "syntax": "qualifiedPrograms:{{{program}}}",
            "allowed": {"EBAY_PLUS", "AUTHENTICITY_GUARANTEE", "AUTHENTICITY_VERIFICATION"},
            "description": "Restrict to listings enrolled in a specific eBay program.",
        },
        # ---- Returns ----
        "returns_accepted": {
            "api_param": "filter",
            "syntax": "returnsAccepted:true",
            "description": "Only return listings that accept returns.",
        },
        # ---- Search Behavior ----
        "search_in_description": {
            "api_param": "filter",
            "syntax": "searchInDescription:true",
            "description": "Extend keyword search to also match listing descriptions.",
        },
        # ---- Sellers ----
        "sellers": {
            "api_param": "filter",
            "syntax": "sellers:{{{sellers}}}",
            "description": "Restrict results to listings from specified sellers.",
        },
        "exclude_sellers": {
            "api_param": "filter",
            "syntax": "excludeSellers:{{{sellers}}}",
            "description": "Exclude listings from specified sellers.",
        },
        "seller_account_types": {
            "api_param": "filter",
            "syntax": "sellerAccountTypes:{{{type}}}",
            "allowed": {"INDIVIDUAL", "BUSINESS"},
            "description": "Filter by seller account type (individual or business).",
        },
        # ---- Exclude Categories ----
        "exclude_category_ids": {
            "api_param": "filter",
            "syntax": "excludeCategoryIds:{{{category_ids}}}",
            "description": "Exclude results from the specified category IDs.",
        },
        # ---- Trust / Rating (derived; limited server-side enforcement) ----
        "seller_trust": {
            "api_param": "filter",
            "syntax": "sellerTrustLevel:{TOP_RATED}",
            "description": "Restrict to Top Rated sellers (where supported).",
        },
    }

    # ---------------------------------------------------------------------------
    # 2. Official Browse API Sort Parameters (ordering, distinct from filters)
    # ---------------------------------------------------------------------------
    SORT_PARAMS: Dict[str, str] = {
        "price_asc": "price",
        "price_desc": "-price",
        "newly_listed": "newlyListed",
        "distance": "distance",
        "best_match": "bestMatch",
        "ending_soonest": "endingSoonest",
        "highest_priced": "-price",
    }

    # ---------------------------------------------------------------------------
    # 3. Attributes verifiable strictly via Local Python Filtering
    # ---------------------------------------------------------------------------
    LOCAL_VERIFIABLE_FIELDS: Set[str] = {
        "deceptive_title",
        "seller_feedback_score",
        "seller_feedback_percentage",
        "title_keyword_exclusion",
        "post_fetch_price_audit",
        "accessory_exclusion",
        "item_specifics_strict",
        "seller_positive_feedback_rate",
    }

    # ---------------------------------------------------------------------------
    # 4. Mobile UI-Only Controls
    #    Toggles in the eBay mobile app filter screen that are NOT exposed
    #    as Browse API filter parameters.
    # ---------------------------------------------------------------------------
    UI_ONLY_FIELDS: Set[str] = {
        "sold_items",
        "completed_items",
        "near_me",
        "deals_savings",
        "benefits_charity",
        "authenticity_guarantee",
        "authorized_seller",
        "top_rated_seller",
        "ebay_plus",
    }

    # ---------------------------------------------------------------------------
    # 5. Item Detail Fields
    #    Available from item-summary or item-detail endpoints, not as Browse
    #    search filter parameters. Require item-detail retrieval for validation.
    # ---------------------------------------------------------------------------
    ITEM_DETAIL_FIELDS: Set[str] = {
        "free_returns",
        "seller_rating",
        "return_terms",
        "dispatch_time",
        "estimated_delivery",
        "item_location_postal_code",
        "listing_end_time",
        "listing_start_time",
    }

    # ---------------------------------------------------------------------------
    # Internal alias set: normalized user-facing names that map to FIELD_FILTERS keys
    # ---------------------------------------------------------------------------
    _FIELD_FILTER_ALIASES: Set[str] = {
        # price
        "price_max", "price_min", "price_range", "max_price", "min_price",
        # condition
        "conditions", "condition_id", "conditionids",
        # buying format
        "buying_format", "buying option", "buyingoptions",
        # free shipping / delivery
        "free_shipping", "shipping", "max_delivery_cost", "maxdeliverycost",
        "delivery_options", "delivery_postal_code", "delivery_country",
        "deliveryoptions", "deliverypostalcode", "deliverycountry",
        # returns
        "returns", "return_policy", "returnsaccepted",
        # sellers
        "seller", "seller_restriction", "exclude_seller",
        "selleraccounttypes",
        # location
        "location", "item_location_country", "itemlocationcountry",
        "item_location_region", "itemlocationregion",
        # pickup
        "pickup", "pickup_country", "pickup_postal_code",
        "pickup_radius", "pickup_radius_unit",
        "pickupcountry", "pickuppostalcode", "pickupradius", "pickupradiusunit",
        # charity
        "charity", "charityonly",
        # priority
        "priority", "prioritylisting",
        # programs
        "program", "qualifiedprograms", "ebay_programs",
        # payment
        "payment", "paymentmethods",
        # search description
        "search_description",
        # bid
        "bid_count", "auction_bids", "bidcount",
        # dates
        "start_date", "itemstartdate", "end_date", "itemenddate",
        # exclude categories
        "exclude_category", "excludecategoryids",
        # seller trust
        "trust", "sellertrust",
        # currency
        "price_currency", "pricecurrency",
        # account type aliases
        "account_type", "seller_account",
    }

    @classmethod
    def is_field_filter(cls, field: str) -> bool:
        f = field.lower().strip()
        return f in cls.FIELD_FILTERS or f in cls._FIELD_FILTER_ALIASES

    @classmethod
    def classify_constraint(
        cls,
        field_name: str,
        category_aspects: Optional[List[str]] = None,
    ) -> ConstraintCapability:
        """Classifies any user constraint into its authoritative operational capability tier."""
        f_norm = field_name.strip().lower()

        # Tier 1: Native Browse API field filters
        if cls.is_field_filter(f_norm):
            return ConstraintCapability.NATIVE_API_FILTER

        # Tier 2: UI-Only toggles (mobile-app controls, no API equivalent)
        if f_norm in cls.UI_ONLY_FIELDS:
            return ConstraintCapability.UI_ONLY

        # Tier 3: Item Detail metadata (needs item-detail retrieval)
        if f_norm in cls.ITEM_DETAIL_FIELDS:
            return ConstraintCapability.ITEM_DETAIL_FIELD

        # Tier 4: Local verification fields (post-fetch Python evaluation)
        if f_norm in cls.LOCAL_VERIFIABLE_FIELDS:
            return ConstraintCapability.LOCAL_VERIFICATION

        # Tier 5: Category Aspects (via Taxonomy API or runtime discovery)
        if category_aspects:
            aspects_norm = [a.lower() for a in category_aspects]
            if f_norm in aspects_norm:
                return ConstraintCapability.CATEGORY_ASPECT

        # Tier 5 continued: known common aspect stems (heuristic)
        common_aspect_stems = {
            "brand", "model", "color", "colour", "size", "shoe size",
            "storage", "ram", "connectivity", "wireless technology",
            "impedance", "features", "material", "form factor", "voltage",
            "type", "screen size", "carrier", "network", "operating system",
            "processor", "capacity", "speed", "style", "pattern", "theme",
            "year", "lock status", "band material", "case size", "ssd",
            "department", "activity", "string configuration", "movement",
            "platform", "wheel size", "bike type", "power source",
            "compatible", "weight", "gender", "age group", "finish",
        }
        if any(stem in f_norm for stem in common_aspect_stems):
            return ConstraintCapability.CATEGORY_ASPECT

        return ConstraintCapability.UNSUPPORTED

    @classmethod
    def get_condition_id(cls, condition_str: str) -> Optional[str]:
        c_clean = str(condition_str).strip().lower()
        if c_clean.isdigit():
            return c_clean
        return cls.FIELD_FILTERS["condition"]["map"].get(c_clean)

    @classmethod
    def get_sort_value(cls, field: str, direction: str = "ascending") -> Optional[str]:
        f = field.lower()
        d = direction.lower()
        if f == "price":
            return "-price" if d in {"desc", "descending"} else "price"
        if f in {"newly_listed", "newest"}:
            return "newlyListed"
        if f == "distance":
            return "distance"
        if f in {"best_match", "bestmatch", "relevance"}:
            return "bestMatch"
        if f in {"ending_soonest", "ending_soon"}:
            return "endingSoonest"
        return None

    @classmethod
    def get_operational_status(
        cls,
        field_name: str,
        category_aspects: Optional[List[str]] = None,
    ) -> FilterStatus:
        """
        Maps any user-requested constraint to one of the 4 authoritative architecture statuses:
          Native      – eBay enforces the filter directly (Browse API filter or aspect_filter).
          Derived     – Application calculates constraint from returned item data.
          Post-filtered – Application retrieves and locally eliminates non-matching items.
          Unsupported – Neither the API nor the available item data can reliably satisfy the need.
        """
        cap = cls.classify_constraint(field_name, category_aspects)
        if cap in (ConstraintCapability.NATIVE_API_FILTER, ConstraintCapability.CATEGORY_ASPECT):
            return FilterStatus.NATIVE
        if cap == ConstraintCapability.ITEM_DETAIL_FIELD:
            return FilterStatus.DERIVED
        if cap == ConstraintCapability.LOCAL_VERIFICATION:
            return FilterStatus.POST_FILTERED
        return FilterStatus.UNSUPPORTED
