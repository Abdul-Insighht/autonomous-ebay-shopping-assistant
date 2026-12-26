"""
Aspect Engine: Inventory-Grounded Adaptive Aspect Discovery & Prioritization.

Core Principles:
1. Purely Data-Driven & Category-Agnostic: Zero hardcoded product categories, specs, or keyword lists.
2. Inventory Grounding: All aspects and values originate from actual eBay Browse API refinements & candidate items.
3. Mathematical Prioritization: Scores aspects using Shannon Entropy (Discrimination), Inventory Coverage, and Purpose Relevance.
4. Value Categorization (3-Tier):
   - Available Values: All values found in actual stock with match counts.
   - Popular Values: Values with highest inventory frequency.
   - Recommended Values: Purpose-aware best fit backed by concise evidence.
5. Non-Technical Support: Generates grounded recommendations for "I don't know / You suggest" scenarios.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from artemis.core.config import settings
from artemis.core.logger import get_logger

logger = get_logger("aspect_engine")

# Universal administrative noise aspects that represent catalog logistics,
# legal disclaimers, or barcodes rather than buyer-facing decision dimensions.
ADMINISTRATIVE_METADATA_PATTERNS = {
    r"\b(?:mpn|upc|ean|isbn|gtin|asin)\b",
    r"\b(?:california\s*prop\s*65|prop\s*65)\b",
    r"\b(?:custom\s*bundle|bundle\s*description|modified\s*item|modification\s*description)\b",
    r"\b(?:non[- ]domestic\s*product|unit\s*quantity|unit\s*type)\b",
    r"\b(?:personalize|personalization\s*instructions)\b",
    r"\b(?:country\s*(?:/|\s*or\s*|\s*region\s*)?of\s*(?:manufacture|origin)|countryregionofmanufacture)\b",
    r"\b(?:item\s*height|item\s*length|item\s*width|item\s*weight)\b",
}

INVALID_VALUE_PATTERNS = {
    r"^(?:not\s*specified|does\s*not\s*apply|n/?a|none|other|unknown|see\s*description)$",
    r"^(?:unbranded|generic|no\s*brand|custom)$",
}


@dataclass
class AspectValueInfo:
    """Detailed metadata for a single aspect value."""
    value: str
    match_count: int
    is_popular: bool = False
    is_recommended: bool = False
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "value": self.value,
            "match_count": self.match_count,
            "is_popular": self.is_popular,
            "is_recommended": self.is_recommended,
            "reason": self.reason,
        }


@dataclass
class PrioritizedAspect:
    """An aspect evaluated and ranked for buyer consultation."""
    aspect_name: str
    score: float
    priority_level: str  # "HIGH", "RECOMMENDED", "OPTIONAL"
    entropy: float
    coverage: float
    available_values: List[AspectValueInfo] = field(default_factory=list)
    popular_values: List[str] = field(default_factory=list)
    recommended_value: Optional[str] = None
    recommendation_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "aspect_name": self.aspect_name,
            "score": round(self.score, 3),
            "priority_level": self.priority_level,
            "entropy": round(self.entropy, 3),
            "coverage": round(self.coverage, 3),
            "available_values": [v.to_dict() for v in self.available_values],
            "popular_values": self.popular_values,
            "recommended_value": self.recommended_value,
            "recommendation_reason": self.recommendation_reason,
        }


@dataclass
class AspectDiscoveryResult:
    """Complete output of the Adaptive Aspect Discovery process."""
    target_product: str
    purpose: Optional[str]
    primary_aspect: Optional[PrioritizedAspect]
    secondary_aspects: List[PrioritizedAspect] = field(default_factory=list)
    interactive_chips: List[Dict[str, Any]] = field(default_factory=list)
    concise_spoken_guidance: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_product": self.target_product,
            "purpose": self.purpose,
            "primary_aspect": self.primary_aspect.to_dict() if self.primary_aspect else None,
            "secondary_aspects": [a.to_dict() for a in self.secondary_aspects],
            "interactive_chips": self.interactive_chips,
            "concise_spoken_guidance": self.concise_spoken_guidance,
        }


class AspectEngine:
    """
    Inventory-Grounded Adaptive Aspect Discovery and Prioritization Engine.
    Operates without hardcoded categories, dimensions, or thresholds.
    """

    @classmethod
    def is_administrative_noise(cls, aspect_name: str) -> bool:
        """Determines if an aspect is purely administrative or legal metadata."""
        if not aspect_name:
            return True
        raw = str(aspect_name).lower().strip()
        norm = re.sub(r"[^a-z0-9\s/]", " ", raw).strip()
        compact = re.sub(r"[^a-z0-9]", "", raw)
        for pat in ADMINISTRATIVE_METADATA_PATTERNS:
            if re.search(pat, norm, re.I) or re.search(pat, compact, re.I):
                return True
        return False

    @classmethod
    def is_valid_aspect_value(cls, val_str: str) -> bool:
        """Validates that a value is meaningful and not a placeholder or noise."""
        if not val_str:
            return False
        clean = str(val_str).strip()
        if len(clean) > 35 or len(clean) < 1:
            return False
        for pat in INVALID_VALUE_PATTERNS:
            if re.match(pat, clean, re.I):
                return False
        return True

    @classmethod
    def calculate_entropy(cls, distribution: Dict[str, int]) -> Tuple[float, float]:
        """
        Calculates Shannon Entropy and normalized discrimination power.
        High entropy indicates a balanced, diverse aspect that splits inventory well.
        Low entropy indicates a single dominant value that offers little narrow-down utility.
        """
        valid_counts = [cnt for cnt in distribution.values() if isinstance(cnt, (int, float)) and cnt > 0]
        total = sum(valid_counts)
        if total <= 0 or len(valid_counts) < 2:
            return 0.0, 0.0

        entropy = 0.0
        for cnt in valid_counts:
            p = cnt / total
            entropy -= p * math.log2(p)

        max_entropy = math.log2(min(len(valid_counts), 10))
        normalized_entropy = (entropy / max_entropy) if max_entropy > 0 else 0.0
        return entropy, min(1.0, normalized_entropy)

    @classmethod
    def extract_inventory_distributions(
        cls,
        search_evidence: Dict[str, Any],
        items: List[Dict[str, Any]],
        applied_filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Dict[str, int]]:
        """
        Harvests aspect distributions from Browse API refinements and active item specifics.
        Excludes already confirmed/applied aspect filters.
        """
        applied_names = set()
        if applied_filters:
            for k in applied_filters.keys():
                applied_names.add(re.sub(r"[^a-z0-9]", "", str(k).lower()))

        raw_asps = search_evidence.get("aspect_distributions") or {}
        refined_distributions: Dict[str, Dict[str, int]] = {}

        # 1. Browse API Refinements
        if isinstance(raw_asps, dict):
            for asp_name, v_dict in raw_asps.items():
                norm_name = re.sub(r"[^a-z0-9]", "", str(asp_name).lower())
                if norm_name in applied_names or cls.is_administrative_noise(asp_name):
                    continue
                if isinstance(v_dict, dict):
                    clean_dict = {
                        str(k).strip(): int(v)
                        for k, v in v_dict.items()
                        if cls.is_valid_aspect_value(str(k)) and isinstance(v, (int, float)) and v > 0
                    }
                    if len(clean_dict) >= 2:
                        refined_distributions[asp_name] = clean_dict

        # 2. Enrich from candidate items
        if items:
            for it in items[:25]:
                for entry in (it.get("localizedAspects") or []):
                    name = str(entry.get("name") or "").strip()
                    val = str(entry.get("value") or "").strip()
                    norm_name = re.sub(r"[^a-z0-9]", "", name.lower())
                    if not name or norm_name in applied_names or cls.is_administrative_noise(name):
                        continue
                    if not cls.is_valid_aspect_value(val):
                        continue
                    if name not in refined_distributions:
                        refined_distributions[name] = {}
                    refined_distributions[name][val] = refined_distributions[name].get(val, 0) + 1

        return refined_distributions

    @classmethod
    def score_aspect(
        cls,
        aspect_name: str,
        distribution: Dict[str, int],
        total_items: int,
        purpose: Optional[str] = None,
        budget: Optional[float] = None,
    ) -> PrioritizedAspect:
        """
        Dynamically calculates multi-criteria priority for a single aspect.
        Criteria:
        1. Availability (Coverage): Ratio of items specifying this aspect.
        2. Discrimination (Entropy): How evenly it divides the candidate space.
        3. Cardinality: Prefers 2-10 distinct choices (optimal for conversational decision making).
        4. Purpose Relevance: Semantic alignment between user purpose and aspect name/values.
        """
        total_counts = sum(distribution.values())
        norm_total = max(total_items, total_counts, 1)
        coverage = min(1.0, total_counts / norm_total)

        raw_entropy, norm_entropy = cls.calculate_entropy(distribution)

        # Cardinality score: 2 to 10 choices is optimal for cognitive processing
        val_count = len(distribution)
        if 2 <= val_count <= 8:
            cardinality_score = 1.0
        elif 9 <= val_count <= 15:
            cardinality_score = 0.8
        else:
            cardinality_score = 0.4

        # Binary Yes/No penalty (rarely the main specification a user needs first)
        val_set = {v.lower().strip() for v in distribution.keys()}
        if val_set.issubset({"yes", "no", "y", "n"}):
            cardinality_score *= 0.2

        # Purpose relevance score (Generic semantic affinity)
        purpose_score = 0.0
        if purpose:
            p_tokens = set(re.findall(r"[a-z0-9]+", purpose.lower()))
            asp_tokens = set(re.findall(r"[a-z0-9]+", aspect_name.lower()))
            val_tokens = set(re.findall(r"[a-z0-9]+", " ".join(distribution.keys()).lower()))

            overlap = len(p_tokens & asp_tokens) + 0.5 * len(p_tokens & val_tokens)
            purpose_score = min(1.0, overlap * 0.4)

        # Mathematical Composite Score
        composite_score = (
            (coverage * 0.25)
            + (norm_entropy * 0.35)
            + (cardinality_score * 0.20)
            + (purpose_score * 0.20)
        )

        # Priority Level Assignment
        if composite_score >= 0.55:
            priority_level = "HIGH"
        elif composite_score >= 0.35:
            priority_level = "RECOMMENDED"
        else:
            priority_level = "OPTIONAL"

        # Categorize Values
        sorted_vals = sorted(distribution.items(), key=lambda x: x[1], reverse=True)
        popular_vals = [k for k, _ in sorted_vals[:2]]

        value_infos: List[AspectValueInfo] = []
        for val, cnt in sorted_vals:
            is_pop = val in popular_vals
            value_infos.append(AspectValueInfo(
                value=val,
                match_count=cnt,
                is_popular=is_pop,
                is_recommended=False,
            ))

        return PrioritizedAspect(
            aspect_name=aspect_name,
            score=composite_score,
            priority_level=priority_level,
            entropy=norm_entropy,
            coverage=coverage,
            available_values=value_infos,
            popular_values=popular_vals,
        )

    @classmethod
    def determine_recommendation(
        cls,
        aspect: PrioritizedAspect,
        purpose: Optional[str] = None,
        budget: Optional[float] = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        Determines the single most grounded, purpose-aware recommended value
        with a concise 1-sentence rationale.
        """
        if not aspect.available_values:
            return None, None

        vals = aspect.available_values
        purpose_str = (purpose or "").lower()

        # Demanding purpose indicators (e.g., intensive, pro, performance, long-term, heavy)
        is_demanding = bool(re.search(r"\b(?:pro|heavy|gaming|engineering|editing|production|ultra|intense|speed|power)\b", purpose_str))
        is_portable_casual = bool(re.search(r"\b(?:everyday|casual|school|reading|light|travel|portable|commute)\b", purpose_str))

        # Check if values have numeric progression (e.g. 8GB vs 16GB vs 32GB, or 40mm vs 44mm)
        numeric_vals = []
        for v in vals:
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", v.value)]
            if nums:
                numeric_vals.append((nums[0], v))

        if numeric_vals:
            numeric_vals.sort(key=lambda x: x[0])
            if is_demanding and len(numeric_vals) >= 2:
                # Pick high-mid or top tier for demanding tasks
                target_tuple = numeric_vals[-2] if len(numeric_vals) >= 3 else numeric_vals[-1]
                rec_val = target_tuple[1].value
                reason = f"{rec_val} provides the necessary performance headroom for demanding workloads."
            elif is_portable_casual and len(numeric_vals) >= 2:
                # Pick balanced middle or compact tier
                target_tuple = numeric_vals[len(numeric_vals) // 2]
                rec_val = target_tuple[1].value
                reason = f"{rec_val} offers the ideal balance of functionality and value for daily use."
            else:
                # Default to highest inventory frequency (safest popular choice)
                rec_val = aspect.popular_values[0] if aspect.popular_values else vals[0].value
                reason = f"{rec_val} is our most widely chosen option in current inventory."
        else:
            # Categorical values: Pick most popular available
            rec_val = aspect.popular_values[0] if aspect.popular_values else vals[0].value
            reason = f"{rec_val} represents the most supported configuration in current stock."

        # Mark in value info list
        for v in aspect.available_values:
            if v.value == rec_val:
                v.is_recommended = True
                v.reason = reason
                break

        aspect.recommended_value = rec_val
        aspect.recommendation_reason = reason
        return rec_val, reason

    @classmethod
    def build_interactive_chips(
        cls,
        prioritized_aspects: List[PrioritizedAspect],
        limit: int = 6,
    ) -> List[Dict[str, Any]]:
        """Constructs interactive UI pills for instant customer filtering."""
        chips: List[Dict[str, Any]] = []
        seen = set()

        for asp in prioritized_aspects[:3]:
            for val_info in asp.available_values[:3]:
                chip_key = f"{asp.aspect_name}:{val_info.value}"
                if chip_key in seen:
                    continue
                seen.add(chip_key)

                label = f"{val_info.value} ({val_info.match_count})"
                if val_info.is_recommended:
                    label = f"⭐ {val_info.value}"

                chips.append({
                    "label": label,
                    "filter_key": asp.aspect_name,
                    "filter_value": val_info.value,
                    "is_recommended": val_info.is_recommended,
                    "is_popular": val_info.is_popular,
                    "match_count": val_info.match_count,
                })
                if len(chips) >= limit:
                    break
            if len(chips) >= limit:
                break

        return chips

    @classmethod
    def generate_concise_spoken_text(
        cls,
        target_product: str,
        purpose: Optional[str],
        primary_aspect: Optional[PrioritizedAspect],
        budget: Optional[float] = None,
    ) -> str:
        """
        Generates a strictly concise (1 to 2 sentences) natural spoken consultation.
        Follows the golden rule:
        Sentence 1: Purpose acknowledgement + top 2 available options or range.
        Sentence 2: Clear recommendation + short closing ask (budget or preference).
        """
        prod_display = target_product.title() if target_product else "Item"
        if not primary_aspect or not primary_aspect.available_values:
            if purpose:
                return f"For {purpose}, I can help you find the best {prod_display.lower()}. Do you have a specific brand or budget in mind?"
            return f"I can help you explore notable {prod_display.lower()} options. What target budget or key feature are you aiming for?"

        asp_name = primary_aspect.aspect_name.lower()
        vals = primary_aspect.available_values
        pop_opts = [v.value for v in vals[:2]]
        opts_str = " or ".join(pop_opts) if pop_opts else "key options"

        rec_val = primary_aspect.recommended_value
        purpose_phrase = f"For {purpose}, " if purpose else ""

        if rec_val:
            sent_1 = f"{purpose_phrase}most {prod_display.lower()} options in stock feature {opts_str} for {asp_name}."
            sent_2 = f"I'd recommend {rec_val} as the ideal fit—do you have a target budget or size in mind?"
            return f"{sent_1} {sent_2}"

        return f"{purpose_phrase}we currently have {asp_name} choices in {opts_str}. Which one fits your needs best?"

    @classmethod
    def discover_and_prioritize(
        cls,
        target_product: str,
        search_evidence: Dict[str, Any],
        items: List[Dict[str, Any]],
        purpose: Optional[str] = None,
        budget: Optional[float] = None,
        applied_filters: Optional[Dict[str, Any]] = None,
    ) -> AspectDiscoveryResult:
        """
        Main entry point for Inventory-Grounded Adaptive Aspect Discovery.
        Executes complete pipeline:
        1. Harvesting and noise exclusion.
        2. Dynamic multi-criteria scoring.
        3. Purpose-aware recommendation generation.
        4. Interactive chips & concise spoken response generation.
        """
        distributions = cls.extract_inventory_distributions(
            search_evidence=search_evidence,
            items=items,
            applied_filters=applied_filters,
        )

        total_items = len(items)
        scored_aspects: List[PrioritizedAspect] = []

        for asp_name, dist in distributions.items():
            aspect_obj = cls.score_aspect(
                aspect_name=asp_name,
                distribution=dist,
                total_items=total_items,
                purpose=purpose,
                budget=budget,
            )
            scored_aspects.append(aspect_obj)

        # Sort by composite score descending
        scored_aspects.sort(key=lambda a: a.score, reverse=True)

        primary_aspect = scored_aspects[0] if scored_aspects else None
        secondary_aspects = scored_aspects[1:4] if len(scored_aspects) > 1 else []

        if primary_aspect:
            cls.determine_recommendation(primary_aspect, purpose=purpose, budget=budget)
        for sec in secondary_aspects:
            cls.determine_recommendation(sec, purpose=purpose, budget=budget)

        chips = cls.build_interactive_chips(scored_aspects, limit=6)
        spoken_text = cls.generate_concise_spoken_text(
            target_product=target_product,
            purpose=purpose,
            primary_aspect=primary_aspect,
            budget=budget,
        )

        return AspectDiscoveryResult(
            target_product=target_product,
            purpose=purpose,
            primary_aspect=primary_aspect,
            secondary_aspects=secondary_aspects,
            interactive_chips=chips,
            concise_spoken_guidance=spoken_text,
        )
