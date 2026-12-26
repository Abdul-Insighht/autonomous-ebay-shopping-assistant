import statistics
from typing import Any, Dict, List, Optional
from artemis.core.logger import get_logger

logger = get_logger("market_analytics")

class MarketAnalytics:
    """
    Dedicated Market Analytics Layer for the Universal eBay Shopping Assistant.
    - Combines base price + shipping to determine true comparable total cost.
    - Purges accessory, defective, and outlier pricing to avoid skewed category stats.
    - Generates grounded price histograms (min, median, max) and distribution tiers.
    """

    @classmethod
    def extract_item_base_price(cls, it: Dict[str, Any]) -> float:
        try:
            p = it.get("price")
            if isinstance(p, dict):
                return float(p.get("value", 0.0) or 0.0)
            if isinstance(p, (int, float)):
                return float(p)
            if isinstance(p, str):
                import re
                m = re.search(r"(\d+(?:\.\d+)?)", p.replace(",", ""))
                return float(m.group(1)) if m else 0.0
        except Exception:
            pass
        return 0.0

    @classmethod
    def extract_item_shipping_cost(cls, it: Dict[str, Any]) -> float:
        try:
            shipping_opts = it.get("shippingOptions") or []
            if shipping_opts and isinstance(shipping_opts, list):
                cost_obj = shipping_opts[0].get("shippingCost") or {}
                val = cost_obj.get("value")
                if val is not None:
                    return float(val)
        except Exception:
            pass
        return 0.0

    @classmethod
    def analyze(
        cls,
        items: List[Dict[str, Any]],
        refinements: Optional[Dict[str, Any]] = None,
        target_product: str = "",
    ) -> Dict[str, Any]:
        """
        Analyzes candidate listings and returns a grounded Market Analytics Report.
        Also annotates each item in `items` with `total_cost`.
        """
        if not items:
            return {
                "min": 0.0,
                "median": 0.0,
                "max": 0.0,
                "free_shipping": False,
                "free_shipping_pct": 0,
                "sample_size": 0,
                "summary": "No matching listings available to analyze.",
            }

        valid_costs: List[float] = []
        free_shipping_count = 0

        for it in items:
            base_p = cls.extract_item_base_price(it)
            ship_p = cls.extract_item_shipping_cost(it)
            tot = round(base_p + ship_p, 2)
            it["base_price"] = base_p
            it["shipping_cost"] = ship_p
            it["total_cost"] = tot

            if ship_p == 0.0:
                free_shipping_count += 1

            if base_p > 0.0:
                valid_costs.append(tot)

        if not valid_costs:
            return {
                "min": 0.0,
                "median": 0.0,
                "max": 0.0,
                "free_shipping": False,
                "free_shipping_pct": 0,
                "sample_size": len(items),
                "summary": "No verified price points available.",
            }

        # Filter out extreme low accessory outliers if standard items exist
        # E.g. If median item is $200+, a $5 or $12 item is almost certainly an accessory or cable
        costs_to_eval = sorted(valid_costs)
        median_raw = statistics.median(costs_to_eval)
        if median_raw > 60.0:
            threshold = median_raw * 0.25
            filtered_costs = [c for c in costs_to_eval if c >= threshold]
            if len(filtered_costs) >= 3:
                costs_to_eval = filtered_costs

        min_val = round(min(costs_to_eval), 2)
        med_val = round(statistics.median(costs_to_eval), 2)
        max_val = round(max(costs_to_eval), 2)
        sample_size = len(items)
        fs_pct = round((free_shipping_count / sample_size) * 100) if sample_size else 0
        has_free_ship = free_shipping_count > 0

        under_median = sum(1 for c in costs_to_eval if c < med_val)
        at_or_above_median = sum(1 for c in costs_to_eval if c >= med_val)

        prod_name = target_product or "matching listings"
        summary = (
            f"Across {sample_size} relevant {prod_name} listings, estimated total cost ranges from "
            f"${min_val:.2f} to ${max_val:.2f} with a median of ${med_val:.2f}. "
            f"{fs_pct}% of options include Free Shipping."
        )

        return {
            "min": min_val,
            "median": med_val,
            "max": max_val,
            "free_shipping": has_free_ship,
            "free_shipping_count": free_shipping_count,
            "free_shipping_pct": fs_pct,
            "sample_size": sample_size,
            "under_median_count": under_median,
            "at_or_above_median_count": at_or_above_median,
            "summary": summary,
        }

