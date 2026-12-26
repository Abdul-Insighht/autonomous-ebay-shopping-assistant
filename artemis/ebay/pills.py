from typing import Any, Dict, List, Optional
from collections import Counter
from backend.filters.filter_merger import FilterMerger
from backend.filters.filter_recommender import FilterRecommender


class AspectPillGenerator:
    """Universal Proactive Aspect Pill Generator.
    Extracts the top 3-5 most discriminative aspect pills from search candidates
    and live Browse refinements using category-agnostic mathematical scoring.
    """

    @classmethod
    def generate_recommendations(
        cls,
        items: List[Dict[str, Any]],
        active_constraints: Dict[str, Any],
        refinements: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Full recommendation report including pills, grouped drawer filters, and advisory hook."""
        category_taxonomy = active_constraints.get("category_taxonomy") or {}
        # Convert category_taxonomy dictionary to TaxonomyClient list format if needed
        tax_list = [
            {"localizedAspectName": k, "aspectValues": [{"localizedValue": v} for v in vals]}
            for k, vals in category_taxonomy.items()
        ] if isinstance(category_taxonomy, dict) else []

        refinements = refinements or active_constraints.get("search_evidence") or {}
        cat_id = active_constraints.get("category_id")
        cat_name = active_constraints.get("category_name")
        q = active_constraints.get("search_query", "")

        merged = FilterMerger.merge(
            taxonomy_aspects=tax_list,
            refinements=refinements,
            category_id=cat_id,
            category_name=cat_name,
            active_constraints=active_constraints,
        )

        return FilterRecommender.recommend(
            merged_filters=merged,
            active_constraints=active_constraints,
            search_query=q,
        )

    @classmethod
    def generate_pills(
        cls,
        items: List[Dict[str, Any]],
        active_constraints: Dict[str, Any],
        refinements: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        # If taxonomy or refinements are available, use the Universal Metadata Engine
        if active_constraints.get("category_taxonomy") or refinements or active_constraints.get("search_evidence"):
            rec = cls.generate_recommendations(items, active_constraints, refinements)
            pills = rec.get("high_priority_pills")
            if pills:
                return pills

        # Dynamic DB/item-grounded fallback (zero hardcoded static pills)
        from backend.ebay.catalog_intelligence import ADMIN_NOISE_ASPECTS

        if not items:
            ci = active_constraints.get("catalog_intelligence") or {}
            toggles = ci.get("toggle_filters") or {}
            toggle_labels = {
                "free_shipping": "Free Shipping",
                "free_returns": "Free Returns",
                "returns_accepted": "Returns Accepted",
                "top_rated_seller": "Top Rated Seller",
                "local_pickup": "Local Pickup",
                "best_offer": "Best Offer",
            }
            dyn_pills = [
                toggle_labels[k] for k, meta in toggles.items()
                if k in toggle_labels and isinstance(meta, dict) and meta.get("available_count", 0) > 0
            ]
            return dyn_pills[:5]

        active_aspects = {str(k).lower() for k in (active_constraints.get("aspect_filters") or {}).keys()}
        counts: Counter = Counter()
        has_free_ship = False
        has_top_rated = False

        for it in items:
            if not isinstance(it, dict):
                continue
            if it.get("topRatedBuyingExperience"):
                has_top_rated = True
            for opt in (it.get("shippingOptions") or []):
                if isinstance(opt, dict) and (
                    str((opt.get("shippingCost") or {}).get("value", "")).strip() in {"0", "0.0", "0.00"}
                    or opt.get("shippingCostType") == "FREE"
                ):
                    has_free_ship = True

            # Read both aspects dict and localizedAspects list
            aspect_pairs: List[tuple[str, str]] = []
            for key, val in (it.get("aspects") or {}).items():
                vals = val if isinstance(val, list) else [val]
                for v in vals:
                    aspect_pairs.append((str(key), str(v)))
            for a in (it.get("localizedAspects") or []):
                if isinstance(a, dict) and a.get("name") and a.get("value"):
                    aspect_pairs.append((str(a["name"]), str(a["value"])))

            for key, v_raw in aspect_pairs:
                k_low = key.strip().lower()
                if k_low in active_aspects or k_low in ADMIN_NOISE_ASPECTS:
                    continue
                v_str = v_raw.strip()
                if v_str and v_str.lower() not in {"does not apply", "not specified", "n/a", "unknown", "unbranded"}:
                    counts[v_str] += 1

        top_aspects = [pill for pill, _ in counts.most_common(4)]
        if has_free_ship and "Free Shipping" not in top_aspects:
            top_aspects.append("Free Shipping")
        if has_top_rated and "Top Rated Seller" not in top_aspects:
            top_aspects.append("Top Rated Seller")

        return top_aspects[:5]


aspect_pill_generator = AspectPillGenerator()
