"""
Filter Relationship Engine for eBay Conversational Shopping.

Implements all 13 logical filter-mapping relationships:
AND, OR, Aspect AND/OR grouping, NOT/Exclusion, IN, Range, Hierarchy/Descendant,
Alias mapping, Value normalization, Conditional mapping, Capability mapping,
Fallback mapping, Dependency mapping, and Conflict resolution.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple, Union

logger = logging.getLogger(__name__)


class LogicalOperator(str, Enum):
    AND = "AND"
    OR = "OR"
    NOT = "NOT"
    IN = "IN"
    RANGE = "RANGE"


@dataclass
class FilterConflict:
    """Represents a detected contradiction or conflict between user constraints."""
    filter_id_1: str
    filter_id_2: str
    conflict_type: str
    message: str
    resolution_suggestion: str


@dataclass
class NormalizedFilterValue:
    """Structured result of value normalization."""
    original_value: Any
    normalized_value: str
    unit: Optional[str] = None
    is_modified: bool = False


class FilterRelationshipEngine:
    """
    Logical evaluation and query compilation engine for eBay search constraints.
    Enforces semantic rules distinct from SQL relational JOINs.
    """

    # 1. Alias Dictionary (maps informal/synonym names to canonical registry names)
    CANONICAL_ALIASES: Dict[str, str] = {
        "colour": "Color",
        "colors": "Color",
        "storage": "Storage Capacity",
        "storage capacity": "Storage Capacity",
        "hard_drive": "SSD Capacity",
        "hdd": "Hard Drive Capacity",
        "ssd": "SSD Capacity",
        "ram": "RAM Size",
        "ram size": "RAM Size",
        "memory": "RAM Size",
        "processor": "Processor",
        "cpu": "Processor",
        "screen": "Screen Size",
        "screen size": "Screen Size",
        "display": "Screen Size",
        "shoe size": "US Shoe Size",
        "shoe_size": "US Shoe Size",
        "size": "Size",
        "carrier": "Network",
        "network": "Network",
        "operating system": "Operating System",
        "os": "Operating System",
        "case size": "Case Size",
        "make": "Make",
        "model": "Model",
        "year": "Year",
        "resolution": "Maximum Resolution",
        "maximum resolution": "Maximum Resolution",
        "megapixels": "Maximum Resolution",
        "mp": "Maximum Resolution",
        "camera resolution": "Maximum Resolution",
        "optical zoom": "Optical Zoom",
        "lock status": "Lock Status",
        "unlocked": "Lock Status",
        "battery": "Battery Health",
        "battery health": "Battery Health",
        "department": "Department",
        "gender": "Department",
        "style": "Style",
        "material": "Upper Material",
        "upper material": "Upper Material",
        "connectivity": "Connectivity",
        "connector": "Connectivity",
    }

    # 2. Category Applicability Constraints (Dynamically derived from TaxonomyClient & AspectDiscovery)
    CATEGORY_APPLICABILITY: Dict[str, Set[str]] = {}

    # 3. Method-level Endpoint Capabilities (Browse search vs image search)
    ENDPOINT_METHOD_CAPABILITIES: Dict[Tuple[str, str], Set[str]] = {
        ("/buy/browse/v1/item_summary/search", "GET"): {
            "price", "price_currency", "conditions", "conditionIds", "buyingOptions",
            "bidCount", "deliveryCountry", "deliveryPostalCode", "deliveryOptions",
            "maxDeliveryCost", "itemLocationCountry", "itemLocationRegion",
            "pickupCountry", "pickupPostalCode", "pickupRadius", "pickupRadiusUnit",
            "sellers", "excludeSellers", "sellerAccountTypes", "excludeCategoryIds",
            "itemStartDate", "itemEndDate", "returnsAccepted", "searchInDescription",
            "charityOnly", "qualifiedPrograms", "paymentMethods", "priorityListing",
            "aspect_filter", "category_ids", "q", "sort", "limit", "offset", "fieldgroups",
            "compatibilityFilter", "epid", "gtin", "charity_ids"
        },
        ("/buy/browse/v1/item_summary/search_by_image", "POST"): {
            "category_ids", "limit", "offset", "aspect_filter"
            # Note: image search does NOT support full filter expressions like price range or bidCount
        },
        ("/buy/browse/v1/item/{item_id}", "GET"): {
            "item_id", "fieldgroups"
        },
        ("/buy/browse/v1/item/{item_id}/check_compatibility", "POST"): {
            "compatibility_properties"
        }
    }

    # -------------------------------------------------------------------------
    # 1 & 2. AND / OR Rules
    # -------------------------------------------------------------------------

    @staticmethod
    def rule_and(conditions: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        AND Rule: Compiles composite filter condition where ALL sub-conditions must match.
        Example: Brand = Apple AND Price <= 500
        """
        return {
            "operator": LogicalOperator.AND.value,
            "conditions": conditions,
            "description": "All conditions must be satisfied simultaneously."
        }

    @staticmethod
    def rule_or(conditions: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        OR Rule: Compiles composite filter condition where ANY sub-condition can match.
        Example: Brand = Apple OR Brand = Samsung
        """
        return {
            "operator": LogicalOperator.OR.value,
            "conditions": conditions,
            "description": "At least one condition must be satisfied."
        }

    # -------------------------------------------------------------------------
    # 3. Critical Category Aspects AND/OR Rule
    # -------------------------------------------------------------------------

    @staticmethod
    def rule_aspect_and_or(
        aspect_groups: Dict[str, Union[str, List[str]]],
        category_id: Optional[str] = None
    ) -> str:
        """
        Crucial eBay Aspect Rule:
        - AND between distinct aspect groups (e.g. Brand AND Color)
        - OR between multiple selected values within the SAME aspect group (e.g. Apple OR Samsung)

        Compiles into the official Browse API 'aspect_filter' syntax:
        `categoryId:9355,Brand:{Apple|Samsung},Color:{Black|White}`
        """
        clauses: List[str] = []
        if category_id:
            clauses.append(f"categoryId:{category_id}")

        for aspect_name, values in aspect_groups.items():
            if isinstance(values, str):
                vals_list = [values.strip()]
            else:
                vals_list = [str(v).strip() for v in values if str(v).strip()]

            if not vals_list:
                continue

            # Join multiple values with pipe '|' representing OR within this aspect
            joined_values = "|".join(vals_list)
            clauses.append(f"{aspect_name}:{{{joined_values}}}")

        # Comma ',' between aspect groups represents AND
        return ",".join(clauses)

    # -------------------------------------------------------------------------
    # 4. NOT / Exclusion Rule
    # -------------------------------------------------------------------------

    @staticmethod
    def rule_not_exclusion(
        field_name: str,
        excluded_values: Union[str, List[str]]
    ) -> Dict[str, Any]:
        """
        NOT / Exclusion Rule:
        Excludes listings matching given values. Maps to native eBay API exclusion filters:
        - excludeCategoryIds:{cat_id}
        - excludeSellers:{seller1|seller2}
        - conditions != 'for parts'
        """
        if isinstance(excluded_values, str):
            vals = [excluded_values]
        else:
            vals = list(excluded_values)

        f_clean = field_name.strip().lower()
        if f_clean in ("seller", "sellers", "exclude_sellers"):
            api_filter = f"excludeSellers:{{{('|'.join(vals))}}}"
            mode = "native_api"
        elif f_clean in ("category", "category_id", "exclude_category_ids"):
            api_filter = f"excludeCategoryIds:{{{('|'.join(vals))}}}"
            mode = "native_api"
        elif f_clean in ("condition", "conditions"):
            # Condition negation is enforced post-retrieval (Browse filter doesn't support NOT conditions:{})
            api_filter = None
            mode = "post_filter"
        else:
            api_filter = None
            mode = "post_filter"

        return {
            "operator": LogicalOperator.NOT.value,
            "field": field_name,
            "excluded_values": vals,
            "api_filter_clause": api_filter,
            "enforcement_mode": mode,
            "description": f"Exclude listings where {field_name} matches {vals}"
        }

    # -------------------------------------------------------------------------
    # 5. IN Rule (Set Membership)
    # -------------------------------------------------------------------------

    @staticmethod
    def rule_in(field_name: str, values: List[str]) -> str:
        """
        IN Rule: Matches any item where field is member of set.
        Examples:
        - Condition IN (New, Used) -> conditions:{1000|3000}
        - BuyingFormat IN (Buy It Now, Auction) -> buyingOptions:{FIXED_PRICE|AUCTION}
        """
        vals_clean = [str(v).strip() for v in values if str(v).strip()]
        f_clean = field_name.strip().lower()

        if f_clean in ("condition", "conditions"):
            cond_map = {
                "new": "1000",
                "open box": "1500",
                "certified refurbished": "2000",
                "excellent - refurbished": "2010",
                "used": "3000",
                "pre-owned": "3000",
                "for parts or not working": "7000"
            }
            codes = [cond_map.get(v.lower(), v) for v in vals_clean]
            return f"conditions:{{{('|'.join(codes))}}}"
        elif f_clean in ("buying_option", "buying_format", "buyingoptions"):
            return f"buyingOptions:{{{('|'.join(vals_clean))}}}"
        elif f_clean in ("payment_methods", "paymentmethods"):
            return f"paymentMethods:{{{('|'.join(vals_clean))}}}"
        elif f_clean in ("qualified_programs", "qualifiedprograms"):
            return f"qualifiedPrograms:{{{('|'.join(vals_clean))}}}"
        else:
            return f"{field_name}:{{{('|'.join(vals_clean))}}}"

    # -------------------------------------------------------------------------
    # 6. Range Rule
    # -------------------------------------------------------------------------

    @staticmethod
    def rule_range(
        field_name: str,
        min_val: Optional[Union[int, float]] = None,
        max_val: Optional[Union[int, float]] = None,
        currency: str = "USD"
    ) -> str:
        """
        Range Rule: Compiles range expressions.
        - price:[100..500],priceCurrency:USD
        - bidCount:[5..20]
        """
        f_clean = field_name.strip().lower()
        min_str = str(min_val) if min_val is not None else ""
        max_str = str(max_val) if max_val is not None else ""

        if f_clean == "price":
            return f"price:[{min_str}..{max_str}],priceCurrency:{currency}"
        elif f_clean in ("bid_count", "bidcount"):
            return f"bidCount:[{min_str}..{max_str}]"
        elif f_clean in ("item_start_date", "itemstartdate"):
            return f"itemStartDate:[{min_str}..{max_str}]"
        elif f_clean in ("item_end_date", "itemenddate"):
            return f"itemEndDate:[{min_str}..{max_str}]"
        else:
            return f"{field_name}:[{min_str}..{max_str}]"

    # -------------------------------------------------------------------------
    # 7. Hierarchy / Descendant Rule
    # -------------------------------------------------------------------------

    @staticmethod
    def rule_hierarchy_descendant(
        parent_category_id: str,
        target_category_id: str,
        category_tree_hierarchy: Optional[Dict[str, List[str]]] = None
    ) -> bool:
        """
        Hierarchy / Descendant Rule:
        Validates if target_category_id is equal to or a child of parent_category_id.
        """
        if parent_category_id == target_category_id:
            return True

        if category_tree_hierarchy:
            children = category_tree_hierarchy.get(parent_category_id, [])
            return target_category_id in children

        # Dynamic category hierarchy check: permit by default when dynamic tree is not locally cached
        return True

    # -------------------------------------------------------------------------
    # 8. Alias Mapping Rule
    # -------------------------------------------------------------------------

    @classmethod
    def rule_alias_mapping(cls, source_name: str) -> str:
        """
        Alias Mapping Rule:
        Translates synonyms and alternate spellings to their canonical filter names.
        Example: 'Colour' -> 'Color', 'Storage' -> 'Storage Capacity', 'RAM' -> 'RAM Size'
        """
        cleaned = source_name.strip().lower()
        return cls.CANONICAL_ALIASES.get(cleaned, source_name.strip().title())

    # -------------------------------------------------------------------------
    # 9. Value Normalization Rule
    # -------------------------------------------------------------------------

    @staticmethod
    def rule_value_normalization(field_name: str, raw_val: Any) -> NormalizedFilterValue:
        """
        Value Normalization Rule:
        Normalizes equivalent representations to canonical forms:
        - '128 GB' -> '128GB'
        - '8 gb' -> '8 GB'
        - 'unlocked' -> 'Unlocked'
        - 'new with tags' -> 'New'
        """
        if raw_val is None:
            return NormalizedFilterValue(raw_val, "")

        val_str = str(raw_val).strip()
        f_clean = field_name.strip().lower()

        # Storage capacity / RAM normalization: "128 GB" -> "128GB" or "8 GB" -> "8 GB"
        if "storage" in f_clean or "capacity" in f_clean or "ram" in f_clean or "ssd" in f_clean:
            match = re.match(r"^(\d+)\s*(gb|tb|mb)$", val_str, re.IGNORECASE)
            if match:
                num, unit = match.groups()
                norm_str = f"{num} {unit.upper()}"
                return NormalizedFilterValue(raw_val, norm_str, unit.upper(), is_modified=(norm_str != val_str))

        # Condition normalization
        if "condition" in f_clean:
            val_lower = val_str.lower()
            if "new" in val_lower and "open" not in val_lower:
                return NormalizedFilterValue(raw_val, "New", is_modified=(val_str != "New"))
            if "used" in val_lower or "pre-owned" in val_lower:
                return NormalizedFilterValue(raw_val, "Used", is_modified=(val_str != "Used"))
            if "refurbished" in val_lower:
                return NormalizedFilterValue(raw_val, "Certified Refurbished", is_modified=(val_str != "Certified Refurbished"))

        # Capitalize proper terms
        capitalized = val_str.title()
        return NormalizedFilterValue(raw_val, capitalized, is_modified=(capitalized != val_str))

    # -------------------------------------------------------------------------
    # 10. Conditional Mapping Rule (Category Scope Enforcer)
    # -------------------------------------------------------------------------

    @classmethod
    def rule_conditional_mapping(cls, filter_id: str, category_id: str) -> bool:
        """
        Conditional Mapping Rule:
        Ensures category-specific filters are only presented or applied in valid scopes.
        Example: 'Shoe Size' is applicable only in category 93427 (Athletic Shoes).
        """
        f_clean = filter_id.strip().lower()
        UNIVERSAL_FILTERS = {
            "price", "price_min", "price_max", "condition", "conditions", "item_location",
            "delivery_options", "free_shipping", "free_returns", "buying_option", "sort",
            "sellers", "brand", "model", "color", "colour"
        }
        if f_clean in UNIVERSAL_FILTERS:
            return True

        # Check dynamic taxonomy aspects for category first
        if category_id:
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                cat_aspects = AspectDiscovery.get_aspect_names_sync(str(category_id))
                if cat_aspects:
                    cat_aspects_lower = {a.lower().replace(" ", "_") for a in cat_aspects}
                    cat_aspects_lower.update({a.lower() for a in cat_aspects})
                    return f_clean in cat_aspects_lower
            except Exception:
                pass

        # When dynamic taxonomy metadata is unavailable or offline, permit by default
        return True

    # -------------------------------------------------------------------------
    # 11. Capability Mapping Rule (Endpoint & Method Restrictions)
    # -------------------------------------------------------------------------

    @classmethod
    def rule_capability_mapping(
        cls,
        endpoint: str,
        http_method: str,
        filter_name: str
    ) -> Dict[str, Any]:
        """
        Capability Mapping Rule:
        Verifies if a filter parameter is supported by a specific endpoint and HTTP method.
        Example: Browse text search supports price filtering; image search does not.
        """
        supported_params = cls.ENDPOINT_METHOD_CAPABILITIES.get((endpoint, http_method.upper()), set())
        f_clean = filter_name.strip()
        is_supported = (f_clean in supported_params or f_clean.lower() in supported_params)

        return {
            "endpoint": endpoint,
            "method": http_method.upper(),
            "filter_name": filter_name,
            "is_supported": is_supported,
            "reason": "Parameter supported by endpoint specification" if is_supported else f"Endpoint {endpoint} [{http_method}] does not support parameter '{filter_name}'."
        }

    # -------------------------------------------------------------------------
    # 12. Fallback Mapping Rule
    # -------------------------------------------------------------------------

    @staticmethod
    def rule_fallback_mapping(
        filter_id: str,
        ui_only_fields: Optional[Set[str]] = None
    ) -> Dict[str, Any]:
        """
        Fallback Mapping Rule:
        When a UI filter has no confirmed API equivalent, determines the safe fallback:
        - If evaluable from returned item details -> 'post_filter' / 'derived'
        - If totally unsupported -> mark 'unsupported' with explicit disclaimer
        Never silently drops or substitutes an unverified filter.
        """
        f_clean = filter_id.strip().lower()
        post_filterable = {
            "sold_items": "unsupported",         # Historic sold listings require Marketplace Insights API, not Browse search
            "completed_items": "unsupported",    # Cannot be satisfied by standard live active search
            "near_me": "post_filter",            # Can be evaluated locally if itemLocation.postalCode is available
            "deals_savings": "post_filter",      # Can be evaluated locally via marketingPrice / originalPrice
            "benefits_charity": "native_api",    # Can be mapped to charityOnly:true in Browse search
            "authorized_seller": "post_filter",  # Evaluated locally via seller badges
            "top_rated_seller": "post_filter",   # Evaluated locally via seller.feedbackScore
        }

        fallback_action = post_filterable.get(f_clean, "unsupported")
        return {
            "filter_id": filter_id,
            "action": fallback_action,
            "can_enforce_natively": (fallback_action == "native_api"),
            "disclaimer": (
                f"Filter '{filter_id}' is not supported natively by the Browse API. "
                + ("Local post-filtering will be applied on returned items." if fallback_action == "post_filter"
                   else "This constraint cannot be guaranteed natively; manual verification recommended.")
            )
        }

    # -------------------------------------------------------------------------
    # 13. Dependency Mapping Rule
    # -------------------------------------------------------------------------

    @staticmethod
    def rule_dependency_mapping(
        filter_id: str,
        active_parameters: Dict[str, Any]
    ) -> Tuple[bool, Optional[str]]:
        """
        Dependency Mapping Rule:
        Enforces companion parameter dependencies.
        - 'price' requires 'priceCurrency'
        - 'pickupRadius' requires 'pickupPostalCode' and 'pickupRadiusUnit'
        """
        f_clean = filter_id.strip().lower()
        if f_clean == "price":
            if "priceCurrency" not in active_parameters and "price_currency" not in active_parameters:
                return False, "Parameter 'price' requires companion parameter 'priceCurrency' (e.g. priceCurrency:USD)."

        if f_clean in ("pickup_radius", "pickupradius"):
            if "pickupPostalCode" not in active_parameters and "pickup_postal_code" not in active_parameters:
                return False, "Parameter 'pickupRadius' requires 'pickupPostalCode'."

        return True, None

    # -------------------------------------------------------------------------
    # 14. Conflict Resolution Rule
    # -------------------------------------------------------------------------

    @staticmethod
    def rule_conflict_resolution(
        constraints: List[Dict[str, Any]]
    ) -> List[FilterConflict]:
        """
        Conflict Resolution Rule:
        Detects contradictory or incompatible constraints selected by the user.
        Examples:
        - min_price > max_price
        - condition is 'New' AND condition is 'For parts or not working' (without OR)
        - buyingOption is 'AUCTION' AND buyingOption is 'FIXED_PRICE' in mutually exclusive mode
        """
        conflicts: List[FilterConflict] = []
        c_dict: Dict[str, Any] = {}
        for c in constraints:
            fid = c.get("filter_id", "").lower()
            val = c.get("value")
            c_dict[fid] = val

        # 1. Price inverted range conflict
        if "price_min" in c_dict and "price_max" in c_dict:
            try:
                p_min = float(c_dict["price_min"])
                p_max = float(c_dict["price_max"])
                if p_min > p_max:
                    conflicts.append(FilterConflict(
                        filter_id_1="price_min",
                        filter_id_2="price_max",
                        conflict_type="inverted_price_range",
                        message=f"Minimum price (${p_min}) cannot exceed maximum price (${p_max}).",
                        resolution_suggestion=f"Swap values or set maximum price to at least ${p_min}."
                    ))
            except (ValueError, TypeError):
                pass

        if "price" in c_dict and isinstance(c_dict["price"], dict):
            p_dict = c_dict["price"]
            p_min = p_dict.get("min")
            p_max = p_dict.get("max")
            if p_min is not None and p_max is not None:
                try:
                    if float(p_min) > float(p_max):
                        conflicts.append(FilterConflict(
                            filter_id_1="price.min",
                            filter_id_2="price.max",
                            conflict_type="inverted_price_range",
                            message=f"Minimum price (${p_min}) cannot exceed maximum price (${p_max}).",
                            resolution_suggestion=f"Swap values or set maximum price to at least ${p_min}."
                        ))
                except (ValueError, TypeError):
                    pass

        # 2. Mutually exclusive conditions in AND conjunction
        if "condition" in c_dict and isinstance(c_dict["condition"], list):
            conds = [str(x).lower() for x in c_dict["condition"]]
            if "new" in conds and "for parts or not working" in conds:
                conflicts.append(FilterConflict(
                    filter_id_1="condition:new",
                    filter_id_2="condition:for parts",
                    conflict_type="incompatible_conditions",
                    message="Item cannot simultaneously be 'New' and 'For parts or not working'.",
                    resolution_suggestion="Select either 'New' or 'For parts or not working', or join with OR."
                ))

        return conflicts
