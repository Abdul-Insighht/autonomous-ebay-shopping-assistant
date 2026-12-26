from typing import Any, Dict, List, Optional, Tuple, Set
from backend.filters.capability_registry import (
    CapabilityRegistry,
    ConstraintCapability,
    FilterStatus,
)
from artemis.core.logger import get_logger

logger = get_logger("filter_validator")


class FilterValidator:
    """
    Validates user-requested constraints and filters against the authoritative
    eBay API capabilities, separating native query parameters from post-fetch
    derived fields and unsupported frontend-only UI toggles.
    """

    @classmethod
    def validate_constraints(
        cls,
        constraints: Dict[str, Any],
        category_aspects: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Audits all constraints in the active session and returns a structured validation
        report separating:
          - native_filters: Supported directly in Browse API parameters.
          - derived_filters: Require item-detail (getItem) lookup for verification.
          - local_filters: Post-fetch Python verification checks (e.g. feedback, accessory purge).
          - unsupported_filters: eBay website UI toggles or invalid controls with explanations.
        """
        report: Dict[str, Any] = {
            "native_filters": {},
            "derived_filters": {},
            "local_filters": {},
            "unsupported_filters": [],
            "diagnostics": [],
        }

        # Check explicit toggles and boolean flags
        boolean_flags = {
            "free_returns": "free_returns",
            "returns_accepted": "returns_accepted",
            "authorized_seller": "authorized_seller",
            "sold_items": "sold_items",
            "completed_items": "completed_items",
            "deals_and_savings": "deals_savings",
            "sale_items": "deals_savings",
            "psa_vault": "psa_vault",
            "search_in_description": "search_in_description",
            "benefits_charity": "charity_only",
            "deals": "deals_savings",
        }

        for flag_key, capability_key in boolean_flags.items():
            if constraints.get(flag_key):
                cap = CapabilityRegistry.classify_constraint(capability_key, category_aspects)
                if cap == ConstraintCapability.NATIVE_API_FILTER:
                    report["native_filters"][flag_key] = constraints[flag_key]
                elif cap == ConstraintCapability.ITEM_DETAIL_FIELD:
                    report["derived_filters"][flag_key] = {
                        "value": constraints[flag_key],
                        "verification_method": "item_detail_lookup",
                        "note": f"{flag_key} is verified via getItem returnTerms, not Browse search filter."
                    }
                elif cap in (ConstraintCapability.UI_ONLY, ConstraintCapability.UNSUPPORTED):
                    report["unsupported_filters"].append({
                        "field": flag_key,
                        "value": constraints[flag_key],
                        "reason": f"'{flag_key}' is an eBay website UI control not exposed as a Browse Search API filter."
                    })
                    report["diagnostics"].append(
                        f"Omitted unsupported toggle '{flag_key}' to prevent Browse API query failure."
                    )

        # Check condition constraints
        conditions = constraints.get("conditions") or []
        if conditions:
            valid_conditions = []
            for c in (conditions if isinstance(conditions, list) else [conditions]):
                cid = CapabilityRegistry.get_condition_id(str(c))
                if cid:
                    valid_conditions.append(cid)
            if valid_conditions:
                report["native_filters"]["condition_ids"] = valid_conditions

        # Check price bounds
        if constraints.get("price_max") is not None or constraints.get("price_min") is not None:
            m_map = {
                "EBAY_US": "USD", "EBAY_GB": "GBP", "EBAY_DE": "EUR", "EBAY_AU": "AUD",
                "EBAY_CA": "CAD", "EBAY_FR": "EUR", "EBAY_IT": "EUR", "EBAY_ES": "EUR",
                "EBAY_JP": "JPY", "EBAY_IN": "INR", "EBAY_NL": "EUR", "EBAY_BE": "EUR",
                "EBAY_AT": "EUR", "EBAY_CH": "CHF", "EBAY_IE": "EUR", "EBAY_PL": "PLN",
                "EBAY_SG": "SGD", "EBAY_MY": "MYR", "EBAY_PH": "PHP", "EBAY_HK": "HKD"
            }
            m_curr = m_map.get(str(constraints.get("marketplace") or "").upper(), "USD")
            report["native_filters"]["price"] = {
                "min": constraints.get("price_min"),
                "max": constraints.get("price_max"),
                "currency": constraints.get("currency") or constraints.get("price_currency") or m_curr,
            }

        # Check category aspects
        aspect_filters = constraints.get("aspect_filters") or {}
        for aspect_name, values in aspect_filters.items():
            cap = CapabilityRegistry.classify_constraint(aspect_name, category_aspects)
            if cap in (ConstraintCapability.CATEGORY_ASPECT, ConstraintCapability.NATIVE_API_FILTER):
                report["native_filters"].setdefault("aspects", {})[aspect_name] = values
            else:
                report["local_filters"].setdefault("aspects", {})[aspect_name] = values

        return report

