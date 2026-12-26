from typing import Any, Dict, List, Optional, Set
from artemis.core.logger import get_logger

logger = get_logger("filter_merger")


class FilterMerger:
    """
    Universal Filter Normalizer and Merger:
    Combines static/dynamic Taxonomy metadata (aspect definitions & constraints),
    live Browse search refinements (aspectDistributions & matchCounts), and Global
    Browse field filters into a single authoritative, category-agnostic filter schema.
    """

    @classmethod
    def merge(
        cls,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
        refinements: Optional[Dict[str, Any]] = None,
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
        active_constraints: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Merges Taxonomy aspect definitions with live Browse refinements and returns
        a list of standardized NormalizedFilter objects.
        """
        refinements = refinements or {}
        taxonomy_aspects = taxonomy_aspects or []
        active_constraints = active_constraints or {}
        active_aspects = active_constraints.get("aspect_filters") or {}

        # 1. Index Taxonomy Aspects by Normalized Name
        tax_map: Dict[str, Dict[str, Any]] = {}
        for item in taxonomy_aspects:
            if isinstance(item, dict):
                name = item.get("localizedAspectName") or item.get("aspect_name")
                if name:
                    tax_map[name.strip().lower()] = item

        # 2. Index Live Browse Aspect Distributions by Normalized Name
        browse_aspect_dist = refinements.get("aspectDistributions") or []
        dict_refinements = refinements.get("aspect_refinements") or refinements.get("aspect_distributions")
        if isinstance(dict_refinements, dict):
            # Convert dictionary format ({aspect: {val: count}} or {aspect: [vals]}) preserving real counts
            browse_aspect_dist = [
                {
                    "localizedAspectName": k,
                    "aspectValueDistributions": [
                        {"localizedAspectValue": v, "matchCount": int(cnt) if isinstance(cnt, (int, float)) else 1}
                        for v, cnt in vals.items()
                    ] if isinstance(vals, dict) else [
                        {"localizedAspectValue": v, "matchCount": 1} for v in vals
                    ],
                }
                for k, vals in dict_refinements.items()
            ]

        live_map: Dict[str, Dict[str, Any]] = {}
        for dist in browse_aspect_dist:
            name = dist.get("localizedAspectName")
            if name:
                live_map[name.strip().lower()] = dist

        # 3. Collect Unified Set of Aspect Names
        all_aspect_keys = set(tax_map.keys()) | set(live_map.keys())
        merged_filters: List[Dict[str, Any]] = []

        for key in sorted(all_aspect_keys):
            tax_entry = tax_map.get(key) or {}
            live_entry = live_map.get(key) or {}

            display_name = (
                tax_entry.get("localizedAspectName")
                or live_entry.get("localizedAspectName")
                or key.title()
            )

            # Metadata properties from Taxonomy
            constraint = tax_entry.get("aspectConstraint") or {}
            data_type = constraint.get("aspectDataType", "STRING")
            cardinality = constraint.get("itemToAspectCardinality", "SINGLE")
            aspect_required = bool(constraint.get("aspectRequired", False))
            aspect_usage = constraint.get("aspectUsage", "RECOMMENDED")

            # Values discovery from Browse (with counts) + Taxonomy allowed values
            applied_for_this = [
                str(v).lower() for v in active_aspects.get(display_name, [])
            ]

            values_seen: Set[str] = set()
            normalized_values: List[Dict[str, Any]] = []

            # Add values observed in live Browse search results
            for val_dist in live_entry.get("aspectValueDistributions") or []:
                raw_val = val_dist.get("localizedAspectValue")
                if raw_val is not None and str(raw_val).strip():
                    val_str = str(raw_val).strip()
                    val_lower = val_str.lower()
                    if val_lower not in values_seen:
                        values_seen.add(val_lower)
                        normalized_values.append({
                            "display_value": val_str,
                            "api_value": val_str,
                            "match_count": int(val_dist.get("matchCount", 1)),
                            "is_applied": val_lower in applied_for_this,
                        })

            # Add values from Taxonomy if not already present from live distribution
            for tax_val in tax_entry.get("aspectValues") or []:
                raw_val = tax_val.get("localizedValue")
                if raw_val is not None and str(raw_val).strip():
                    val_str = str(raw_val).strip()
                    val_lower = val_str.lower()
                    if val_lower not in values_seen:
                        values_seen.add(val_lower)
                        normalized_values.append({
                            "display_value": val_str,
                            "api_value": val_str,
                            "match_count": 0,
                            "is_applied": val_lower in applied_for_this,
                        })

            # Calculate live matches and availability
            total_live_matches = sum(v["match_count"] for v in normalized_values)
            availability = "AVAILABLE" if total_live_matches > 0 else "METADATA_ONLY"

            filter_obj = {
                "filter_id": f"aspect:{key.replace(' ', '_')}",
                "display_name": display_name,
                "filter_type": "CATEGORY_ASPECT",
                "category_id": category_id,
                "category_name": category_name,
                "api_mapping": {
                    "parameter": "aspect_filter",
                    "aspect_name": display_name,
                },
                "metadata": {
                    "data_type": data_type,
                    "cardinality": cardinality,
                    "aspect_required": aspect_required,
                    "aspect_usage": aspect_usage,
                },
                "values": normalized_values,
                "availability": availability,
                "total_live_matches": total_live_matches,
                "distinct_value_count": len(normalized_values),
                "is_applied": bool(applied_for_this),
            }
            merged_filters.append(filter_obj)

        # 4. Attach Standard Global Browse Filters (Condition, Buying Option, Shipping)
        global_filters = cls._build_global_filters(refinements, active_constraints)
        return global_filters + merged_filters

    @classmethod
    def _build_global_filters(
        cls,
        refinements: Dict[str, Any],
        active_constraints: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Constructs standardized records for common global Browse API field filters."""
        globals_list = []

        # Condition Refinements
        cond_dists = refinements.get("conditionDistributions") or []
        cond_applied = [str(c).lower() for c in (active_constraints.get("conditions") or [])]
        cond_values = []
        for c in cond_dists:
            c_name = c.get("condition", "Condition")
            c_id = str(c.get("conditionId", ""))
            count = int(c.get("matchCount", 1))
            cond_values.append({
                "display_value": c_name,
                "api_value": c_id,
                "match_count": count,
                "is_applied": (c_name.lower() in cond_applied or c_id in cond_applied),
            })

        if cond_values:
            globals_list.append({
                "filter_id": "global:condition",
                "display_name": "Condition",
                "filter_type": "GLOBAL_FIELD",
                "api_mapping": {"parameter": "filter", "field": "conditionIds"},
                "values": cond_values,
                "availability": "AVAILABLE",
                "total_live_matches": sum(v["match_count"] for v in cond_values),
                "is_applied": bool(cond_applied),
            })

        # Buying Format Refinements
        buying_dists = refinements.get("buyingOptionDistributions") or []
        buy_applied = str(active_constraints.get("buying_option", "")).upper()
        buy_values = []
        for b in buying_dists:
            b_opt = b.get("buyingOption", "")
            count = int(b.get("matchCount", 1))
            label = "Buy It Now" if b_opt == "FIXED_PRICE" else "Auction" if b_opt == "AUCTION" else b_opt
            buy_values.append({
                "display_value": label,
                "api_value": b_opt,
                "match_count": count,
                "is_applied": b_opt == buy_applied,
            })

        if buy_values:
            globals_list.append({
                "filter_id": "global:buying_option",
                "display_name": "Buying Format",
                "filter_type": "GLOBAL_FIELD",
                "api_mapping": {"parameter": "filter", "field": "buyingOptions"},
                "values": buy_values,
                "availability": "AVAILABLE",
                "total_live_matches": sum(v["match_count"] for v in buy_values),
                "is_applied": bool(buy_applied),
            })

        # Free Shipping
        globals_list.append({
            "filter_id": "global:free_shipping",
            "display_name": "Free Shipping",
            "filter_type": "GLOBAL_FIELD",
            "api_mapping": {"parameter": "filter", "field": "maxDeliveryCost:0"},
            "values": [{"display_value": "Free Shipping", "api_value": "0", "match_count": 0, "is_applied": bool(active_constraints.get("free_shipping"))}],
            "availability": "SUPPORTED",
            "is_applied": bool(active_constraints.get("free_shipping")),
        })

        # Returns Accepted
        globals_list.append({
            "filter_id": "global:returns_accepted",
            "display_name": "Returns Accepted",
            "filter_type": "GLOBAL_FIELD",
            "api_mapping": {"parameter": "filter", "field": "returnsAccepted:true"},
            "values": [{"display_value": "Returns Accepted", "api_value": "true", "match_count": 0, "is_applied": bool(active_constraints.get("returns_accepted"))}],
            "availability": "SUPPORTED",
            "is_applied": bool(active_constraints.get("returns_accepted")),
        })

        # Free Returns
        globals_list.append({
            "filter_id": "global:free_returns",
            "display_name": "Free Returns",
            "filter_type": "GLOBAL_FIELD",
            "api_mapping": {"parameter": "filter", "field": "returnsAccepted:true"},
            "values": [{"display_value": "Free Returns", "api_value": "true", "match_count": 0, "is_applied": bool(active_constraints.get("free_returns"))}],
            "availability": "SUPPORTED",
            "is_applied": bool(active_constraints.get("free_returns")),
        })

        # Authorized / Top Rated Seller
        globals_list.append({
            "filter_id": "global:authorized_seller",
            "display_name": "Authorized Seller",
            "filter_type": "GLOBAL_FIELD",
            "api_mapping": {"parameter": "filter", "field": "topRatedBuyingExperience:true"},
            "values": [{"display_value": "Authorized / Top Rated Seller", "api_value": "true", "match_count": 0, "is_applied": bool(active_constraints.get("authorized_seller"))}],
            "availability": "SUPPORTED",
            "is_applied": bool(active_constraints.get("authorized_seller")),
        })

        # Deals & Savings
        globals_list.append({
            "filter_id": "global:deals_and_savings",
            "display_name": "Deals & Savings",
            "filter_type": "GLOBAL_FIELD",
            "api_mapping": {"parameter": "filter", "field": "priceDrop:true"},
            "values": [{"display_value": "Deals & Savings", "api_value": "true", "match_count": 0, "is_applied": bool(active_constraints.get("deals_and_savings"))}],
            "availability": "SUPPORTED",
            "is_applied": bool(active_constraints.get("deals_and_savings")),
        })

        # Item Location
        globals_list.append({
            "filter_id": "global:item_location",
            "display_name": "Item Location",
            "filter_type": "GLOBAL_FIELD",
            "api_mapping": {"parameter": "filter", "field": "itemLocationCountry"},
            "values": [{"display_value": str(active_constraints.get("item_location") or "US Only"), "api_value": str(active_constraints.get("item_location") or "US"), "match_count": 0, "is_applied": bool(active_constraints.get("item_location"))}],
            "availability": "SUPPORTED",
            "is_applied": bool(active_constraints.get("item_location")),
        })

        return globals_list

