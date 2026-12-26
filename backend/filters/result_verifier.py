from typing import Any, Dict, List, Optional
from backend.intent.constraint_normalizer import CanonicalIntent
from backend.filters.compatibility_validator import CompatibilityValidationResult
from backend.filters.capability_registry import FilterFamily

class ResultVerifier:
    """
    Audits search result items against canonical constraints and generates
    the authoritative constraint lifecycle audit trail scorecard.
    Guarantees no filter is silently dropped or falsely claimed.
    """

    @classmethod
    def verify_and_audit(
        cls,
        intent: CanonicalIntent,
        validation_result: CompatibilityValidationResult,
        items: List[Dict[str, Any]],
        compiled_params: Dict[str, str],
    ) -> List[Dict[str, Any]]:
        scorecard: List[Dict[str, Any]] = []

        # 1. Price Verification
        price_c = intent.get_constraint("price")
        if price_c:
            price_applied = "price:[" in compiled_params.get("filter", "")
            price_verified = False
            if items:
                all_match = True
                p_max = None
                p_min = None
                for c in intent.get_constraints_by_field("price"):
                    if c.operator == "lte":
                        p_max = float(c.value)
                    elif c.operator == "gte":
                        p_min = float(c.value)
                    elif c.operator == "eq":
                        p_max = float(c.value)
                        p_min = float(c.value)

                for it in items:
                    val = float(it.get("price", {}).get("value", 0.0))
                    if p_max is not None and val > p_max:
                        all_match = False
                    if p_min is not None and val < p_min:
                        all_match = False
                price_verified = all_match

            scorecard.append({
                "constraint": "price",
                "filter_family": FilterFamily.FIELD_FILTER.value,
                "parameter": "filter",
                "value": f"operator={price_c.operator}, value={price_c.value} {price_c.currency or 'USD'}",
                "status": "Verified" if price_verified else ("Applied" if price_applied else "Unsupported"),
                "details": f"Browse API filter: {compiled_params.get('filter', '')}"
            })

        # 2. Buying Format
        bf_c = intent.get_constraint("buying_option") or intent.get_constraint("buying_format")
        if bf_c:
            applied = "buyingOptions:" in compiled_params.get("filter", "")
            scorecard.append({
                "constraint": "buying_format",
                "filter_family": FilterFamily.FIELD_FILTER.value,
                "parameter": "filter",
                "value": str(bf_c.value),
                "status": "Applied" if applied else "Unsupported",
                "details": f"buyingOptions:{{{bf_c.value}}}"
            })

        # 3. Sort Order
        if intent.sort:
            applied = "sort" in compiled_params
            scorecard.append({
                "constraint": "sort",
                "filter_family": FilterFamily.SORT_PARAM.value,
                "parameter": "sort",
                "value": f"{intent.sort.field} ({intent.sort.direction})",
                "status": "Applied" if applied else "Unsupported",
                "details": f"sort={compiled_params.get('sort', '')} (Ordering parameter, distinct from filter)"
            })

        # 4. Delivery / Free Shipping
        deliv_c = intent.get_constraint("delivery") or intent.get_constraint("free_shipping")
        if deliv_c:
            deliv_applied = "maxDeliveryCost:0" in compiled_params.get("filter", "")
            scorecard.append({
                "constraint": "delivery",
                "filter_family": FilterFamily.FIELD_FILTER.value,
                "parameter": "filter",
                "value": "Free Shipping",
                "status": "Applied" if deliv_applied else "Unsupported",
                "details": "maxDeliveryCost:0" if deliv_applied else "Free shipping filter"
            })

        # 5. Returns Accepted
        ret_c = intent.get_constraint("returns_accepted") or intent.get_constraint("returns") or intent.get_constraint("return_policy")
        if ret_c:
            ret_applied = "returnsAccepted:true" in compiled_params.get("filter", "")
            scorecard.append({
                "constraint": "returns_accepted",
                "filter_family": FilterFamily.FIELD_FILTER.value,
                "parameter": "filter",
                "value": "Returns Accepted",
                "status": "Applied" if ret_applied else "Unsupported",
                "details": "returnsAccepted:true" if ret_applied else "Returns accepted filter"
            })

        # 6. Sellers
        seller_c = intent.get_constraint("sellers") or intent.get_constraint("seller")
        if seller_c:
            s_applied = "sellers:" in compiled_params.get("filter", "")
            scorecard.append({
                "constraint": "sellers",
                "filter_family": FilterFamily.FIELD_FILTER.value,
                "parameter": "filter",
                "value": str(seller_c.value),
                "status": "Applied" if s_applied else "Unsupported",
                "details": f"sellers:{{{seller_c.value}}}" if s_applied else "Seller restriction filter"
            })

        # 7. Category Aspects
        for vc in validation_result.validated_constraints:
            if vc.family == FilterFamily.ASPECT_FILTER:
                aspect_applied = vc.canonical_key in compiled_params.get("aspect_filter", "")
                scorecard.append({
                    "constraint": vc.canonical_key,
                    "filter_family": FilterFamily.ASPECT_FILTER.value,
                    "parameter": "aspect_filter",
                    "value": str(vc.constraint.value),
                    "status": "Applied" if aspect_applied else "Unsupported",
                    "details": f"{vc.canonical_key}:{{{vc.constraint.value}}}" if aspect_applied else "Aspect not in category taxonomy"
                })
            elif vc.family == FilterFamily.LOCAL_FILTER:
                scorecard.append({
                    "constraint": vc.canonical_key,
                    "filter_family": FilterFamily.LOCAL_FILTER.value,
                    "parameter": "local_verifier",
                    "value": str(vc.constraint.value),
                    "status": "Local",
                    "details": vc.details
                })
            elif vc.family == FilterFamily.UNSUPPORTED:
                scorecard.append({
                    "constraint": vc.canonical_key,
                    "filter_family": FilterFamily.UNSUPPORTED.value,
                    "parameter": "none",
                    "value": str(vc.constraint.value),
                    "status": "Unsupported",
                    "details": vc.details
                })

        return scorecard
