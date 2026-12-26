import re
from typing import Any, Dict, List, Optional
from artemis.core.logger import get_logger

logger = get_logger("filter_recommender")


class FilterRecommender:
    """
    Universal Dynamic Filter Recommender:
    Evaluates merged filters using multi-criteria mathematical scoring:
      Score = 0.35 * R + 0.25 * A + 0.20 * V + 0.10 * C + 0.10 * P
    Partitions 30-40+ category filters into:
      1. High-Priority Action Pills (Top 3-4 clickable chips for fast narrow-down).
      2. Structured Filter Drawer Groups (Primary Specs, Dimensions, Aesthetics, Logistics).
      3. Conversational Advisory Hook (single high-leverage question for the personal shopper).
    """

    DIMENSION_KEYWORDS = {"width", "length", "height", "depth", "size", "diameter", "dimensions", "screen size", "capacity"}
    AESTHETIC_KEYWORDS = {"color", "colour", "finish", "wood tone", "shape", "style", "theme", "pattern", "material", "tabletop material"}

    @classmethod
    def recommend(
        cls,
        merged_filters: List[Dict[str, Any]],
        active_constraints: Optional[Dict[str, Any]] = None,
        search_query: str = "",
    ) -> Dict[str, Any]:
        """
        Calculates relevance scores across all available filters and returns
        high-priority chips and organized drawer groups.
        """
        active_constraints = active_constraints or {}
        active_aspects = active_constraints.get("aspect_filters") or {}
        q_lower = f"{search_query} {active_constraints.get('search_query', '')}".lower()

        scored_aspects: List[Dict[str, Any]] = []

        # Find maximum match count for normalization
        max_matches = max(
            (f.get("total_live_matches", 0) for f in merged_filters if f.get("filter_type") == "CATEGORY_ASPECT"),
            default=1
        ) or 1

        for f in merged_filters:
            if f.get("filter_type") != "CATEGORY_ASPECT":
                continue

            name = f["display_name"]
            name_lower = name.lower()
            meta = f.get("metadata") or {}
            values = f.get("values") or []

            # 1. R: User Requirement / Intent Relevance (0.0 to 1.0)
            r_score = 0.2
            # Explicit mention in query
            if name_lower in q_lower:
                r_score = 1.0
            elif any(word in q_lower for word in name_lower.split()):
                r_score = 0.7
            # Universal key indicators across all retail categories
            if any(k in name_lower for k in [
                "brand", "model", "type", "size", "color", "colour", "material", "finish",
                "style", "capacity", "compatibility", "storage", "ram", "processor",
                "power", "speed", "shape", "fit", "gender", "department", "features",
                "occasion", "voltage", "scale", "seating"
            ]):
                r_score = max(r_score, 0.8)

            # 2. A: Aspect Applicability from Taxonomy (0.0 to 1.0)
            usage = meta.get("aspect_usage", "OPTIONAL")
            if meta.get("aspect_required"):
                a_score = 1.0
            elif usage == "RECOMMENDED":
                a_score = 0.8
            else:
                a_score = 0.5

            # 3. V: Value Variance / Discriminative Power (0.0 to 1.0)
            # Aspects that divide listings into multiple choices (2 to 8) provide maximum discriminative power
            num_choices = len([v for v in values if v.get("match_count", 0) > 0])
            if num_choices >= 3:
                v_score = 1.0
            elif num_choices == 2:
                v_score = 0.75
            elif num_choices == 1:
                v_score = 0.3
            else:
                v_score = 0.0

            # 4. C: Coverage (0.0 to 1.0)
            live_matches = f.get("total_live_matches", 0)
            c_score = min(1.0, live_matches / max_matches)

            # 5. P: User Preference / Unanswered Factor (0.0 to 1.0)
            # If already applied, reduce score so we don't ask about already resolved filters
            is_applied = name in active_aspects or any(v.get("is_applied") for v in values)
            p_score = 0.1 if is_applied else 1.0

            # Multi-criteria score
            total_score = (
                0.35 * r_score +
                0.25 * a_score +
                0.20 * v_score +
                0.10 * c_score +
                0.10 * p_score
            )

            scored_aspects.append({
                **f,
                "score": round(total_score, 4),
                "is_applied": is_applied,
            })

        # Sort aspects by descending score
        scored_aspects.sort(key=lambda x: x["score"], reverse=True)

        # ---------------------------------------------------------
        # 1. Generate High-Priority Action Pills (Top 3-4 Discriminative Chips)
        # ---------------------------------------------------------
        pills: List[str] = []
        _noise_vals = {"not specified", "does not apply", "n/a", "unknown", "unbranded", "none"}
        for aspect in scored_aspects:
            if aspect["is_applied"]:
                continue
            # Pick top live value sorted by match_count descending, ignoring placeholder values
            raw_vals = [
                v for v in aspect.get("values", [])
                if str(v.get("display_value") or "").strip().lower() not in _noise_vals
            ]
            valid_vals = sorted(
                [v for v in raw_vals if v.get("match_count", 0) > 0] or raw_vals,
                key=lambda x: x.get("match_count", 0),
                reverse=True,
            )
            if valid_vals:
                top_v = valid_vals[0]
                disp_v = str(top_v["display_value"]).strip()
                asp_name = aspect["display_name"]
                count = top_v.get("match_count", 0)
                if disp_v.lower() in q_lower and count > 0:
                    continue
                if count > 0:
                    pill_text = f"{asp_name}: {disp_v} ({count})" if len(f"{asp_name}: {disp_v}") < 26 else f"{disp_v} ({count})"
                else:
                    pill_text = f"{asp_name}: {disp_v}" if len(asp_name) < 14 else disp_v
                if pill_text not in pills:
                    pills.append(pill_text)
            if len(pills) >= 4:
                break

        # Only suggest Free Shipping when evidence/global filter capability is present in merged_filters
        # (never blindly suggest unverified Top Rated Seller or unsupported toggles).
        has_free_shipping_filter = any(
            str(f.get("filter_id") or f.get("display_name") or "").lower() in ("free_shipping", "free shipping")
            and f.get("availability", "SUPPORTED") in ("SUPPORTED", "LIVE_AVAILABLE", "API_SUPPORTED")
            for f in merged_filters
        )
        if has_free_shipping_filter and not active_constraints.get("free_shipping") and len(pills) < 5:
            pills.append("Free Shipping")

        # ---------------------------------------------------------
        # 2. Group Filters into Structured Drawer Categories
        # ---------------------------------------------------------
        primary_specs = []
        dimensions = []
        aesthetics = []
        additional = []

        for aspect in scored_aspects:
            n_low = aspect["display_name"].lower()
            if any(dim in n_low for dim in cls.DIMENSION_KEYWORDS):
                dimensions.append(aspect)
            elif any(aes in n_low for aes in cls.AESTHETIC_KEYWORDS):
                aesthetics.append(aspect)
            elif aspect["score"] >= 0.55:
                primary_specs.append(aspect)
            else:
                additional.append(aspect)

        filter_groups = {
            "primary_specifications": primary_specs[:8],
            "dimensions_and_sizing": dimensions[:6],
            "style_and_aesthetics": aesthetics[:8],
            "logistics_and_trust": [f for f in merged_filters if f.get("filter_type") == "GLOBAL_FIELD"],
            "additional_attributes": additional[:15],
        }

        # ---------------------------------------------------------
        # 3. Conversational Advisory Hook (Personal Shopper Next Question)
        # ---------------------------------------------------------
        conversational_hook = None
        for aspect in scored_aspects:
            if not aspect["is_applied"]:
                val_names = [v["display_value"] for v in aspect.get("values", []) if v.get("match_count", 0) > 0][:3]
                if len(val_names) >= 2:
                    asp_name = aspect["display_name"]
                    sample_vals = ", ".join(val_names[:-1]) + f", or {val_names[-1]}"
                    conversational_hook = (
                        f"For {asp_name}, common options include {sample_vals}. "
                        f"Do you have a specific {asp_name.lower()} in mind?"
                    )
                    break

        return {
            "high_priority_pills": pills[:5],
            "filter_groups": filter_groups,
            "conversational_hook": conversational_hook,
            "ranked_aspects": [a["display_name"] for a in scored_aspects[:10]],
            "total_aspects_discovered": len(scored_aspects),
        }

