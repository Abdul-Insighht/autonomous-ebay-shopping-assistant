"""Compiles extracted search constraints into official eBay Browse API query parameters.
100% dynamic taxonomy leaf grounding, zero product-specific dictionaries, zero DOMAIN_MAPPINGS.
"""

from __future__ import annotations

import logging
import re
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import urlencode

logger = logging.getLogger(__name__)


class RequirementClassification(str, Enum):
    CORE_PRODUCT_IDENTITY = "core_product_identity"
    ESSENTIAL_DESCRIPTIVE = "essential_descriptive"
    VARIABLE_STRUCTURED_ATTRIBUTE = "variable_structured"
    COMMERCIAL_FILTER = "commercial_filter"
    UNSUPPORTED_REQUIREMENT = "unsupported_requirement"


class AspectCompiler:
    """Compiles extracted search constraints into official eBay Browse API query parameters.
    100% dynamic taxonomy leaf grounding, metadata-driven query compilation, zero product-specific dictionaries.
    """

    # Generic aspect categories based on taxonomy semantic roles
    IDENTITY_ASPECT_TOKENS = {"brand", "model", "product line", "character", "theme", "mpn"}
    DESCRIPTIVE_ASPECT_TOKENS = {
        "material", "fabric", "movement", "style", "features", "feature",
        "pattern", "mechanism", "waterproof", "vintage", "retro", "type"
    }
    VARIABLE_ASPECT_TOKENS = {
        "color", "colour", "size", "shoe size", "dress size", "capacity",
        "ram", "storage", "ssd", "hdd", "resolution", "screen size", "display size",
        "case size", "dimensions", "width", "length", "quantity"
    }

    # Official eBay Browse API Condition protocol IDs
    CONDITION_MAP = {
        "new": "1000",
        "open box": "1500",
        "like new": "1500",
        "certified refurbished": "2000",
        "excellent refurbished": "2010",
        "very good refurbished": "2020",
        "good refurbished": "2030",
        "refurbished": "2000|2010|2020|2030",
        "seller refurbished": "2500",
        "used": "3000",
        "pre owned": "3000",
        "for parts": "7000",
    }

    @staticmethod
    def _valid_ebay_category_id(category_id: Any) -> Optional[str]:
        """Validate numeric eBay category ID."""
        if not category_id:
            return None
        c_str = str(category_id).strip()
        return c_str if c_str.isdigit() and int(c_str) > 0 else None

    @classmethod
    def infer_category_id(cls, query: str) -> Optional[str]:
        """Dynamic Category Resolution via Taxonomy Grounding & Shared Resolver."""
        if not query:
            return None
        try:
            from backend.ebay.category_resolver import CategoryResolver
            cat_id, _, _ = CategoryResolver.resolve_category_sync(query)
            valid = cls._valid_ebay_category_id(cat_id)
            if valid:
                return valid
        except Exception as e:
            logger.debug(f"CategoryResolver lookup failed: {e}")
        return None

    @classmethod
    def sanitize_search_query(cls, query: str) -> str:
        """Sanitizes user search query removing punctuation while preserving alphanumeric tokens."""
        q = re.sub(r"[^\w\s\-\.]", " ", str(query or ""))
        return " ".join(q.split()).strip()

    @classmethod
    def classify_requirement(
        cls,
        aspect_name: str,
        value: str,
        taxonomy_meta: Optional[Dict[str, Any]] = None,
        filter_applied: bool = True,
        product_identity: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Dynamically classifies an aspect requirement into semantic categories
        using category taxonomy metadata and application status, eliminating hardcoded product rules.
        """
        asp_low = str(aspect_name or "").strip().lower()
        val_str = str(value or "").strip()

        # 1. Check if filter is actually applied to API request
        if not filter_applied:
            return {
                "name": aspect_name,
                "value": val_str,
                "validated": bool(taxonomy_meta),
                "classification": RequirementClassification.UNSUPPORTED_REQUIREMENT,
                "query_removable": False,
                "reason": "Filter was not applied to API request",
            }

        # 2. Check taxonomy validation
        validated = True
        if taxonomy_meta is not None:
            if not taxonomy_meta:
                validated = False
            else:
                allowed_vals = [
                    str(v.get("localizedValue", "")).lower()
                    for v in taxonomy_meta.get("aspectValues", [])
                    if v.get("localizedValue")
                ]
                if allowed_vals and val_str.lower() not in allowed_vals:
                    validated = False

        if not validated:
            return {
                "name": aspect_name,
                "value": val_str,
                "validated": False,
                "classification": RequirementClassification.UNSUPPORTED_REQUIREMENT,
                "query_removable": False,
                "reason": "Aspect or value not validated in category taxonomy",
            }

        # 3. Check for Core Product Identity (brand, model, product line)
        if any(tok in asp_low for tok in cls.IDENTITY_ASPECT_TOKENS):
            return {
                "name": aspect_name,
                "value": val_str,
                "validated": True,
                "classification": RequirementClassification.CORE_PRODUCT_IDENTITY,
                "query_removable": False,
                "reason": "Core product identity descriptor (brand, model, line)",
            }

        # 4. Check for Essential Descriptive Attribute (material, style, movement, features)
        if any(tok in asp_low for tok in cls.DESCRIPTIVE_ASPECT_TOKENS):
            return {
                "name": aspect_name,
                "value": val_str,
                "validated": True,
                "classification": RequirementClassification.ESSENTIAL_DESCRIPTIVE,
                "query_removable": False,
                "reason": "Essential descriptive attribute (material, style, movement, features)",
            }

        # 5. Check if Variable Structured Attribute (removable from keyword query when filter applied)
        is_variable = False
        if any(tok in asp_low for tok in cls.VARIABLE_ASPECT_TOKENS):
            is_variable = True
        elif taxonomy_meta:
            constraint = taxonomy_meta.get("aspectConstraint", {})
            if constraint.get("aspectApplicableTo") == "ITEM":
                is_variable = True

        if is_variable:
            return {
                "name": aspect_name,
                "value": val_str,
                "query_representation": val_str,
                "validated": True,
                "classification": RequirementClassification.VARIABLE_STRUCTURED_ATTRIBUTE,
                "query_removable": True,
                "reason": "Validated variable structured attribute applied to API filter",
            }

        # Safe fallback: preserve attribute in query
        return {
            "name": aspect_name,
            "value": val_str,
            "validated": True,
            "classification": RequirementClassification.ESSENTIAL_DESCRIPTIVE,
            "query_removable": False,
            "reason": "Safe preservation of non-variable attribute",
        }

    @classmethod
    def _remove_validated_phrase(
        cls,
        query: str,
        query_term: str,
        aspect_name: str = "",
        product_identity: Optional[str] = None,
    ) -> str:
        """Removes a validated phrase from search query using generic token-aware word boundaries.
        Never removes tokens that form compound product identity or model names.
        """
        if not query or not query_term:
            return query

        v = query_term.strip()
        asp_low = str(aspect_name or "").lower().strip()

        # Dynamic keywords derived from the aspect name itself (e.g. 'RAM Size' -> ['ram', 'size'])
        asp_words = [
            re.escape(w) for w in re.split(r"[^a-zA-Z0-9]+", asp_low)
            if len(w) >= 2 and w not in {"the", "and", "for", "with", "item", "aspect"}
        ]
        asp_prefix_pat = rf"(?:(?:{'|'.join(asp_words)})\s+)?" if asp_words else ""
        asp_suffix_pat = rf"(?:\s+(?:{'|'.join(asp_words)}))?" if asp_words else ""

        # Generic token-aware pattern generation based on value structure
        digits_unit_match = re.match(r"^(\d+(?:\.\d+)?)\s*([a-zA-Z\"']*)$", v)
        patterns: List[str] = []

        if digits_unit_match:
            num = digits_unit_match.group(1)
            unit = digits_unit_match.group(2)
            if unit:
                # Value has explicit unit: match '16GB', '16 GB', '16-GB' with optional aspect prefix/suffix
                patterns.append(rf"\b{asp_prefix_pat}{re.escape(num)}\s*{re.escape(unit)}{asp_suffix_pat}\b")
                patterns.append(rf"\b{asp_prefix_pat}{re.escape(num)}-{re.escape(unit)}{asp_suffix_pat}\b")
            else:
                # Purely numeric value (e.g. shoe size '10'):
                # Match when accompanied by aspect descriptor token (e.g. 'size 10', '10 size')
                if asp_words:
                    patterns.append(rf"\b(?:{'|'.join(asp_words)})\s+{re.escape(num)}\b")
                    patterns.append(rf"\b{re.escape(num)}\s+(?:{'|'.join(asp_words)})\b")
                # Also match standalone number if bounded by standard measurement unit in query
                patterns.append(rf"\b{asp_prefix_pat}{re.escape(num)}\s*(?:in|inch|inches|\"|gb|tb|mb|mp)?{asp_suffix_pat}\b")
        else:
            # Word-based value (e.g. 'Brown', 'Large')
            patterns.append(rf"\b{asp_prefix_pat}{re.escape(v)}{asp_suffix_pat}\b")
            v_nospace = v.replace(" ", "")
            if v_nospace != v:
                patterns.append(rf"\b{asp_prefix_pat}{re.escape(v_nospace)}{asp_suffix_pat}\b")

        res = query
        for pat in patterns:
            try:
                matches = list(re.finditer(pat, res, flags=re.IGNORECASE))
            except re.error:
                continue

            for m in reversed(matches):
                start, end = m.start(), m.end()
                # Identity preservation: never strip if token overlaps with product identity
                if product_identity and product_identity.lower() in query.lower():
                    pi_start = query.lower().find(product_identity.lower())
                    pi_end = pi_start + len(product_identity)
                    if not (end <= pi_start or start >= pi_end):
                        continue
                res = res[:start] + " " + res[end:]

        cleaned = " ".join(res.split()).strip()
        # Safety guard: never leave empty query
        return cleaned if cleaned else query

    @classmethod
    def _strip_facet_from_query(
        cls,
        query: str,
        aspect_or_name: Union[str, Dict[str, Any]],
        val: Optional[str] = None,
        *,
        validated_aspect: Optional[Dict[str, Any]] = None,
        filter_applied: bool = True,
        taxonomy_meta: Optional[Dict[str, Any]] = None,
        product_identity: Optional[str] = None,
    ) -> str:
        """Universally remove validated variable facet values from query to avoid duplication.
        Preserves core product identity, material, and essential style descriptors.
        Accepts either validated_aspect metadata dictionary or (aspect_name, val) signature for backward compatibility.
        """
        # If passed as a validated_aspect dictionary directly
        if isinstance(aspect_or_name, dict):
            va = aspect_or_name
        elif validated_aspect is not None:
            va = validated_aspect
        else:
            # Construct classification dynamically from aspect_name and val
            aspect_name = str(aspect_or_name)
            v_str = str(val or "").strip()
            va = cls.classify_requirement(
                aspect_name=aspect_name,
                value=v_str,
                taxonomy_meta=taxonomy_meta,
                filter_applied=filter_applied,
                product_identity=product_identity,
            )

        if not va.get("validated", False) or not va.get("query_removable", False):
            return query

        query_term = va.get("query_representation") or va.get("value")
        if not query_term:
            return query

        return cls._remove_validated_phrase(
            query=query,
            query_term=query_term,
            aspect_name=va.get("name", ""),
            product_identity=product_identity,
        )

    @classmethod
    def strip_facet_from_query(
        cls,
        query: str,
        validated_aspect: Dict[str, Any],
        product_identity: Optional[str] = None,
    ) -> str:
        """Alias for metadata-driven facet removal using validated aspect dictionary."""
        return cls._strip_facet_from_query(query, validated_aspect, product_identity=product_identity)

    # Explicit capability classification for boolean toggles NOT enforceable via Browse API search
    BROWSE_UNSUPPORTED_TOGGLES: Dict[str, Tuple[str, Optional[str], str]] = {
        "sold_items": ("UNSUPPORTED_IN_BROWSE_SEARCH", None, "Historical sold listings are not filterable via Browse API search."),
        "completed_items": ("UNSUPPORTED_IN_BROWSE_SEARCH", None, "Completed listings are not filterable via Browse API search."),
        "free_returns": ("UI_ONLY", "NATIVE_EBAY_UI", "Free returns requires native eBay UI toggle or local shipping-policy verification."),
        "authorized_seller": ("UI_ONLY", "NATIVE_EBAY_UI", "Authorized seller toggle is not a native Browse API search filter."),
        "deals_and_savings": ("UI_ONLY", "NATIVE_EBAY_UI", "Deals & Savings toggle requires native eBay UI or Deal API."),
        "sale_items": ("UI_ONLY", "NATIVE_EBAY_UI", "Sale items toggle is not a native Browse API search filter."),
        "listed_as_lots": ("UI_ONLY", "NATIVE_EBAY_UI", "Listed as lots toggle is not a native Browse API search filter."),
        "psa_vault": ("UNSUPPORTED_IN_BROWSE_SEARCH", None, "PSA Vault is not supported as a Browse API search filter."),
    }

    @classmethod
    def compile(cls, constraints: Dict[str, Any]) -> Dict[str, str]:
        """Compiles constraints into official eBay Browse API query parameters."""
        return cls.compile_with_report(constraints)["params"]

    @classmethod
    def compile_with_report(cls, constraints: Dict[str, Any]) -> Dict[str, Any]:
        """Unified capability-aware Browse API compiler.

        Integrates FieldFilterCompiler currency/field rules, CapabilityRegistry
        definitions, SortCompiler sort modes, Declarative toggle statuses, and
        ambiguity-safe Taxonomy aspect compilation.

        Returns ``{"params": Dict[str, str], "filter_statuses": List[Dict[str, Any]]}``.
        """
        from backend.filters.field_filter_compiler import FieldFilterCompiler
        from backend.filters.capability_registry import CapabilityRegistry

        params: Dict[str, str] = {}
        filters: List[str] = []
        filter_statuses: List[Dict[str, Any]] = []

        def _rec(fid: str, capability: str, channel: Optional[str], status: str, value: Any = True, reason: Optional[str] = None):
            entry: Dict[str, Any] = {
                "filter_id": fid,
                "requested": True,
                "capability": capability,
                "execution_channel": channel,
                "status": status,
                "value": value,
            }
            if reason:
                entry["reason"] = reason
            filter_statuses.append(entry)

        # 1. Base keyword query
        query_val = constraints.get("search_query") or constraints.get("query") or ""
        clean_q = cls.sanitize_search_query(query_val)

        # 2. Category ID
        raw_cat_id = constraints.get("category_id")
        cat_id = cls._valid_ebay_category_id(raw_cat_id) or cls.infer_category_id(clean_q)
        if cat_id:
            params["category_ids"] = str(cat_id)

        # 3. Universal Field Filters (Price with marketplace-inferred currency, Conditions, Buying Options, etc.)
        p_min = constraints.get("price_min")
        p_max = constraints.get("price_max")
        marketplace = constraints.get("marketplace")
        curr = constraints.get("currency") or FieldFilterCompiler._infer_currency(marketplace)

        if p_min is not None and p_max is not None:
            filters.append(f"price:[{p_min}..{p_max}],priceCurrency:{curr}")
            _rec("price", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", {"min": p_min, "max": p_max, "currency": curr})
        elif p_max is not None:
            filters.append(f"price:[..{p_max}],priceCurrency:{curr}")
            _rec("price", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", {"max": p_max, "currency": curr})
        elif p_min is not None:
            filters.append(f"price:[{p_min}..],priceCurrency:{curr}")
            _rec("price", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", {"min": p_min, "currency": curr})

        # Conditions
        cond_req = constraints.get("conditions")
        if cond_req:
            cond_list = cond_req if isinstance(cond_req, list) else [cond_req]
            cond_ids: List[str] = []
            for c in cond_list:
                c_str = str(c).lower().replace("-", " ").strip()
                cid = cls.CONDITION_MAP.get(c_str) or CapabilityRegistry.get_condition_id(c_str)
                if cid:
                    cond_ids.append(cid)
            if cond_ids:
                unique_ids = list(dict.fromkeys("|".join(cond_ids).split("|")))
                filters.append(f"conditions:{{{('|'.join(unique_ids))}}}")
                _rec("condition", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", unique_ids)

        # Buying Options (FIXED_PRICE, AUCTION, BEST_OFFER, CLASSIFIED)
        buying_opt = constraints.get("buying_option")
        if buying_opt:
            b_vals = buying_opt if isinstance(buying_opt, (list, tuple, set)) else [buying_opt]
            allowed_bo = set(CapabilityRegistry.FIELD_FILTERS.get("buying_option", {}).get("allowed", ("FIXED_PRICE", "AUCTION", "BEST_OFFER", "CLASSIFIED")))
            valid_bo = [str(b).upper().replace(" ", "_") for b in b_vals if str(b).upper().replace(" ", "_") in allowed_bo]
            if valid_bo:
                filters.append(f"buyingOptions:{{{ '|'.join(dict.fromkeys(valid_bo)) }}}")
                _rec("buying_option", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", valid_bo)

        # Free Shipping / Delivery Options
        if constraints.get("free_shipping") or str(constraints.get("delivery_options") or "").upper() == "FREE":
            filters.append("maxDeliveryCost:0")
            _rec("free_shipping", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", True)
        if constraints.get("delivery_options") and str(constraints.get("delivery_options")).upper() != "FREE":
            d_opt = str(constraints["delivery_options"]).upper().strip()
            filters.append(f"deliveryOptions:{{{d_opt}}}")
            _rec("delivery_options", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", d_opt)

        # Returns Accepted
        if constraints.get("returns_accepted"):
            filters.append("returnsAccepted:true")
            _rec("returns_accepted", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", True)

        # Sellers / Exclude Sellers
        if constraints.get("sellers"):
            s_vals = constraints["sellers"] if isinstance(constraints["sellers"], (list, tuple, set)) else [constraints["sellers"]]
            s_str = "|".join(str(s).strip() for s in s_vals if str(s).strip())
            if s_str:
                filters.append(f"sellers:{{{s_str}}}")
                _rec("sellers", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", s_str)
        if constraints.get("exclude_sellers"):
            es_vals = constraints["exclude_sellers"] if isinstance(constraints["exclude_sellers"], (list, tuple, set)) else [constraints["exclude_sellers"]]
            es_str = "|".join(str(s).strip() for s in es_vals if str(s).strip())
            if es_str:
                filters.append(f"excludeSellers:{{{es_str}}}")
                _rec("exclude_sellers", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", es_str)

        # Delivery Country & Postal Code
        if constraints.get("delivery_country"):
            dc = str(constraints["delivery_country"]).upper().strip()
            filters.append(f"deliveryCountry:{dc}")
            _rec("delivery_country", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", dc)
        if constraints.get("delivery_postal_code"):
            dpc = str(constraints["delivery_postal_code"]).strip()
            filters.append(f"deliveryPostalCode:{dpc}")
            _rec("delivery_postal_code", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", dpc)

        # Item Location Country & Region
        loc_val = constraints.get("item_location_country") or constraints.get("item_location")
        if loc_val:
            country_codes = CapabilityRegistry.FIELD_FILTERS.get("item_location", {}).get("country_codes", {})
            cc = country_codes.get(str(loc_val).lower().strip(), str(loc_val).upper().strip())
            filters.append(f"itemLocationCountry:{cc}")
            _rec("item_location_country", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", cc)
        if constraints.get("item_location_region"):
            reg_val = str(constraints["item_location_region"]).upper().strip()
            filters.append(f"itemLocationRegion:{reg_val}")
            _rec("item_location_region", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", reg_val)

        # Local Pickup (Country, Postal Code, Radius)
        if constraints.get("pickup_country"):
            filters.append(f"pickupCountry:{str(constraints['pickup_country']).upper().strip()}")
            _rec("pickup_country", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", constraints["pickup_country"])
        if constraints.get("pickup_postal_code"):
            filters.append(f"pickupPostalCode:{str(constraints['pickup_postal_code']).strip()}")
            _rec("pickup_postal_code", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", constraints["pickup_postal_code"])
        if constraints.get("pickup_radius") is not None:
            unit = str(constraints.get("pickup_radius_unit") or "mi").strip()
            filters.append(f"pickupRadius:{constraints['pickup_radius']},pickupRadiusUnit:{unit}")
            _rec("pickup_radius", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", f"{constraints['pickup_radius']}{unit}")

        # Bid Count Range
        if constraints.get("bid_count") is not None:
            bc = constraints["bid_count"]
            if isinstance(bc, dict):
                b_min = bc.get("min", "")
                b_max = bc.get("max", "")
                filters.append(f"bidCount:[{b_min}..{b_max}]")
            else:
                filters.append(f"bidCount:[..{bc}]")
            _rec("bid_count", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", bc)

        # Listing Start / End Dates
        if constraints.get("listing_start_date"):
            filters.append(f"itemStartDate:[{constraints['listing_start_date']}]")
            _rec("listing_start_date", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", constraints["listing_start_date"])
        if constraints.get("listing_end_date"):
            filters.append(f"itemEndDate:[{constraints['listing_end_date']}]")
            _rec("listing_end_date", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", constraints["listing_end_date"])

        # Payment Methods, Charity, Priority Listing, Search in Description, Seller Account Types, Qualified Programs, Exclude Categories
        if constraints.get("payment_methods"):
            pm = constraints["payment_methods"]
            pm_str = "|".join(str(x).upper().strip() for x in (pm if isinstance(pm, list) else [pm]))
            filters.append(f"paymentMethods:{{{pm_str}}}")
            _rec("payment_methods", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", pm_str)
        if constraints.get("charity_only") or constraints.get("benefits_charity"):
            filters.append("charityOnly:true")
            _rec("charity_only", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", True)
        if constraints.get("priority_listing"):
            filters.append("priorityListing:{true}")
            _rec("priority_listing", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", True)
        if constraints.get("search_in_description"):
            filters.append("searchInDescription:true")
            _rec("search_in_description", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", True)
        if constraints.get("seller_account_types"):
            sat = str(constraints["seller_account_types"]).upper().strip()
            if sat in ("INDIVIDUAL", "BUSINESS"):
                filters.append(f"sellerAccountTypes:{{{sat}}}")
                _rec("seller_account_types", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", sat)

        q_progs: List[str] = []
        if constraints.get("authenticity_guarantee"):
            q_progs.append("AUTHENTICITY_GUARANTEE")
        if constraints.get("ebay_plus"):
            q_progs.append("EBAY_PLUS")
        if constraints.get("qualified_programs"):
            qp = constraints["qualified_programs"]
            q_progs.extend(str(x).upper().strip() for x in (qp if isinstance(qp, list) else [qp]) if str(x).strip())
        if q_progs:
            qp_str = "|".join(dict.fromkeys(q_progs))
            filters.append(f"qualifiedPrograms:{{{qp_str}}}")
            _rec("qualified_programs", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", qp_str)

        if constraints.get("exclude_category_ids"):
            ec = constraints["exclude_category_ids"]
            ec_str = "|".join(str(x).strip() for x in (ec if isinstance(ec, list) else [ec]) if str(x).strip())
            if ec_str:
                filters.append(f"excludeCategoryIds:{{{ec_str}}}")
                _rec("exclude_category_ids", "NATIVE_API_FILTER", "BROWSE_API", "COMPILED", ec_str)

        # Explicitly report UI-only / Browse-unsupported toggles (never silently pretend applied!)
        for toggle_key, (cap_kind, exec_ch, reason) in cls.BROWSE_UNSUPPORTED_TOGGLES.items():
            if constraints.get(toggle_key):
                _rec(
                    toggle_key,
                    cap_kind,
                    exec_ch,
                    "PENDING" if exec_ch else "UNSUPPORTED",
                    True,
                    reason=reason,
                )

        # 4. Dynamic Aspect Filter Compilation (with ambiguity protection)
        taxonomy_aspect_map: Dict[str, Dict[str, Any]] = {}
        if cat_id:
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                tax_data = AspectDiscovery.get_aspects_for_category_sync(str(cat_id)) or []
                for asp in tax_data:
                    name = asp.get("localizedAspectName")
                    if name:
                        taxonomy_aspect_map[name.lower()] = asp
            except Exception as e:
                logger.debug(f"Taxonomy aspect discovery failed: {e}")

        aspect_filters = dict(constraints.get("aspect_filters") or {})
        if constraints.get("size") and "size" not in [k.lower() for k in aspect_filters]:
            aspect_filters["Size"] = [constraints["size"]]
        if constraints.get("brand") and "brand" not in [k.lower() for k in aspect_filters]:
            aspect_filters["Brand"] = [constraints["brand"]]
        if constraints.get("color") and "color" not in [k.lower() for k in aspect_filters]:
            aspect_filters["Color"] = [constraints["color"]]
        compiled_aspect_tokens: List[str] = []

        for req_name, req_vals in aspect_filters.items():
            if str(req_name).startswith("_"):
                continue
            req_vals_list = req_vals if isinstance(req_vals, list) else [req_vals]
            clean_vals = [str(v).strip() for v in req_vals_list if str(v).strip()]
            if not clean_vals:
                continue

            # Ground against taxonomy with ambiguity guard:
            # 1) Exact match; 2) Unambiguous stem match (if 2+ distinct taxonomy aspects match -> AMBIGUOUS!)
            matched_aspect_name = None
            is_ambiguous = False
            if req_name.lower() in taxonomy_aspect_map:
                matched_aspect_name = taxonomy_aspect_map[req_name.lower()].get("localizedAspectName")
            else:
                req_stem = re.sub(r"[^a-z0-9]", "", req_name.lower())
                candidates = [
                    tax_obj.get("localizedAspectName")
                    for tax_low, tax_obj in taxonomy_aspect_map.items()
                    if req_stem and req_stem in re.sub(r"[^a-z0-9]", "", tax_low)
                ]
                if len(candidates) == 1:
                    matched_aspect_name = candidates[0]
                elif len(candidates) > 1:
                    is_ambiguous = True
                    _rec(
                        f"aspect:{req_name}",
                        "AMBIGUOUS_ASPECT",
                        None,
                        "AMBIGUOUS",
                        clean_vals,
                        reason=f"Ambiguous aspect '{req_name}' matched multiple taxonomy aspects: {candidates[:4]}",
                    )

            if matched_aspect_name and cat_id and not is_ambiguous:
                asp_meta = taxonomy_aspect_map.get(matched_aspect_name.lower(), {})
                allowed_vals = {
                    v.get("localizedValue", "").lower(): v.get("localizedValue")
                    for v in asp_meta.get("aspectValues", [])
                    if v.get("localizedValue")
                }
                valid_vals = []
                for cv in clean_vals:
                    cv_low = cv.lower()
                    if not allowed_vals or cv_low in allowed_vals:
                        valid_vals.append(allowed_vals.get(cv_low, cv))
                    else:
                        if cv not in clean_q:
                            clean_q = f"{clean_q} {cv}".strip()

                if valid_vals:
                    val_str = "|".join(dict.fromkeys(valid_vals))
                    compiled_aspect_tokens.append(f"{matched_aspect_name}:{{{val_str}}}")
                    _rec(f"aspect:{matched_aspect_name}", "ASPECT_FILTER", "BROWSE_API", "COMPILED", valid_vals)
                    for cv in clean_vals:
                        clean_q = cls._strip_facet_from_query(
                            clean_q,
                            matched_aspect_name,
                            cv,
                            filter_applied=True,
                            taxonomy_meta=asp_meta,
                        )
            else:
                for cv in clean_vals:
                    if cv not in clean_q:
                        clean_q = f"{clean_q} {cv}".strip()

        raw_measurements = aspect_filters.get("_measurements") or []
        for meas in raw_measurements:
            meas_str = str(meas).strip()
            meas_low = meas_str.lower()
            matched = False
            for tax_low, tax_obj in taxonomy_aspect_map.items():
                allowed_vals = {
                    v.get("localizedValue", "").lower(): v.get("localizedValue")
                    for v in tax_obj.get("aspectValues", [])
                    if v.get("localizedValue")
                }
                if meas_low in allowed_vals:
                    asp_name = tax_obj.get("localizedAspectName")
                    canonical_val = allowed_vals[meas_low]
                    compiled_aspect_tokens.append(f"{asp_name}:{{{canonical_val}}}")
                    matched = True
                    break
            if not matched and meas_str not in clean_q:
                clean_q = f"{clean_q} {meas_str}".strip()

        if compiled_aspect_tokens and cat_id:
            params["aspect_filter"] = f"categoryId:{cat_id}," + ",".join(compiled_aspect_tokens)

        if filters:
            params["filter"] = ",".join(filters)

        params["q"] = clean_q or "all"
        params["limit"] = str(constraints.get("limit", 20))
        params["fieldgroups"] = "FULL"

        # 5. Complete Sort Compilation (aligned with SortCompiler & CapabilityRegistry)
        sort_param = constraints.get("sort")
        if sort_param:
            sort_low = str(sort_param).lower().strip()
            sort_map = {
                "price": "price",
                "price_asc": "price",
                "lowest": "price",
                "price_desc": "-price",
                "highest": "-price",
                "highest_priced": "-price",
                "newly_listed": "newlyListed",
                "recent": "newlyListed",
                "ending_soonest": "endingSoonest",
                "ending": "endingSoonest",
                "distance": "distance",
                "nearest": "distance",
                "best_match": "bestMatch",
            }
            if sort_low in sort_map:
                params["sort"] = sort_map[sort_low]
                _rec("sort", "NATIVE_API_SORT", "BROWSE_API", "COMPILED", params["sort"])

        return {"params": params, "filter_statuses": filter_statuses}

    @classmethod
    def compile_four_buckets(
        cls,
        constraints: Dict[str, Any],
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Categorizes constraints into the 4 functional recommendation buckets."""
        b1_explicit: Dict[str, Any] = {}
        for k, v in (constraints.get("aspect_filters") or {}).items():
            if not str(k).startswith("_") and v:
                vals = v if isinstance(v, list) else [v]
                clean_vals = [str(val).strip() for val in vals if str(val).strip()]
                if clean_vals:
                    b1_explicit[k] = clean_vals

        internal_keys = (
            "aspect_filters", "price_max", "price_min", "conditions", "limit",
            "sort", "search_query", "query", "use_case", "currency", "raw_query",
            "requested_requirements", "source", "free_shipping", "returns_accepted",
            "buying_option", "category_id", "soft_price_target"
        )
        for k, v in constraints.items():
            if k in internal_keys:
                continue
            if v not in (None, "", [], {}):
                b1_explicit[k.replace("_", " ").title()] = v if isinstance(v, list) else [str(v)]

        if constraints.get("price_max"):
            b1_explicit["Price_Max"] = constraints["price_max"]
        if constraints.get("price_min"):
            b1_explicit["Price_Min"] = constraints["price_min"]
        if constraints.get("conditions"):
            b1_explicit["Condition"] = constraints["conditions"]

        b2_popular: List[str] = []
        for asp in (taxonomy_aspects or [])[:6]:
            n = asp.get("localizedAspectName")
            if n and n not in b1_explicit:
                b2_popular.append(n)

        b3_use_case = {"use_case": constraints.get("use_case")} if constraints.get("use_case") else {}
        b4_ranking = {
            "sort": constraints.get("sort"),
            "price_preference": constraints.get("price_preference"),
        }

        return {
            "explicit_constraints": b1_explicit,
            "popular_aspects": b2_popular,
            "use_case_signals": b3_use_case,
            "ranking_signals": b4_ranking,
        }

    @classmethod
    def resolve_conversational_option(
        cls,
        option_text: str,
        category_taxonomy: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Resolves natural conversational selections against authoritative eBay taxonomy."""
        opt_clean = str(option_text or "").strip().lower()

        # Check against authoritative taxonomy aspects dynamically
        if category_taxonomy:
            for asp in category_taxonomy:
                asp_name = asp.get("localizedAspectName")
                for val_obj in asp.get("aspectValues", []):
                    val_str = val_obj.get("localizedValue")
                    if val_str and val_str.lower() in opt_clean:
                        return {
                            "conversation_value": option_text,
                            "execution_mapping": {
                                "aspect_name": asp_name,
                                "aspect_value": val_str,
                            },
                            "mapping_status": "VERIFIED",
                            "bucket": "EXPLICIT_CONSTRAINTS",
                        }

        # If no exact taxonomy match, treat as consultative use-case signal
        return {
            "conversation_value": option_text,
            "execution_mapping": None,
            "mapping_status": "NO_EXACT_TAXONOMY_MATCH",
            "bucket": "USE_CASE",
        }

    @classmethod
    def compile_constraint_report(
        cls,
        constraints: Dict[str, Any],
        api_params: Dict[str, str],
        items: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """Compiles transparent audit report of which constraints applied to eBay API."""
        report: List[Dict[str, Any]] = []

        if constraints.get("price_max") is not None:
            applied = "price" in api_params.get("filter", "")
            report.append({
                "constraint": "Price Max",
                "filter_family": "filter",
                "parameter": "price",
                "value": constraints["price_max"],
                "status": "Applied" if applied else "Unsupported",
            })

        for ak, av in (constraints.get("aspect_filters") or {}).items():
            if str(ak).startswith("_"):
                continue
            aspect_applied = ak in api_params.get("aspect_filter", "")
            report.append({
                "constraint": ak,
                "filter_family": "aspect_filter",
                "parameter": "aspect_filter",
                "value": av,
                "status": "Applied" if aspect_applied else "Unsupported",
            })

        return report

    @classmethod
    def compile_mobile_search_url(cls, constraints: Dict[str, Any]) -> str:
        """Constructs an official eBay mobile search URL cleanly."""
        base_url = "https://www.ebay.com/sch/i.html"
        params: List[Tuple[str, str]] = []

        q = constraints.get("search_query") or constraints.get("query") or ""
        clean_q = cls.sanitize_search_query(q)

        # Deduplicate only variable facets (Color, Size, Brand) from mobile search keywords
        # Preserving core product identity, material, and style descriptors in q!
        aspect_filters = dict(constraints.get("aspect_filters") or {})
        if constraints.get("size") and "size" not in [k.lower() for k in aspect_filters]:
            aspect_filters["Size"] = [constraints["size"]]
        if constraints.get("brand") and "brand" not in [k.lower() for k in aspect_filters]:
            aspect_filters["Brand"] = [constraints["brand"]]
        if constraints.get("color") and "color" not in [k.lower() for k in aspect_filters]:
            aspect_filters["Color"] = [constraints["color"]]

        for req_name, req_vals in aspect_filters.items():
            if str(req_name).startswith("_"):
                continue
            req_vals_list = req_vals if isinstance(req_vals, list) else [req_vals]
            for v in req_vals_list:
                clean_q = cls._strip_facet_from_query(clean_q, req_name, str(v))
        clean_q = " ".join(clean_q.split()).strip()

        params.append(("_nkw", clean_q or "all"))

        cat_id = constraints.get("category_id") or cls.infer_category_id(clean_q)
        if cat_id and str(cat_id).isdigit():
            params.append(("_sacat", str(cat_id)))

        p_max = constraints.get("price_max")
        if p_max is not None:
            params.append(("_udhi", str(int(p_max) if float(p_max).is_integer() else p_max)))

        p_min = constraints.get("price_min")
        if p_min is not None:
            params.append(("_udlo", str(int(p_min) if float(p_min).is_integer() else p_min)))

        cond_req = constraints.get("conditions")
        if cond_req:
            cond_list = cond_req if isinstance(cond_req, list) else [cond_req]
            cond_ids: List[str] = []
            for c in cond_list:
                c_str = str(c).lower().replace("-", " ").strip()
                if c_str in cls.CONDITION_MAP:
                    cond_ids.append(cls.CONDITION_MAP[c_str])
            if cond_ids:
                params.append(("LH_ItemCondition", "|".join(dict.fromkeys(cond_ids))))

        return f"{base_url}?{urlencode(params)}"
