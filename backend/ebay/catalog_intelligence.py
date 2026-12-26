"""Unified DB/Redis-first Catalog Intelligence Service.

Reads eBay Taxonomy aspects, live market aspect distributions, price quartiles,
popular brands, condition breakdowns, and user preferences from Redis -> DB
before any conversational guidance or interview question is generated.
Falls back to live eBay APIs with write-through to DB + Redis on cache miss.
"""
from __future__ import annotations

import hashlib
import statistics
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from artemis.core.config import settings
from artemis.core.logger import get_logger

logger = get_logger("catalog_intelligence")

DEFAULT_INTEL_TTL_SECONDS = 900  # 15 minutes for category/aspect catalog intelligence
LISTING_FRESHNESS_TTL_SECONDS = 120  # 2 minutes for individual listing price/availability freshness
INTEL_SCHEMA_VERSION = "v2"  # Bump whenever CatalogIntelligence serialized payload changes

# Administrative / barcode / packaging aspects that are never useful buyer guidance
ADMIN_NOISE_ASPECTS = {
    "mpn", "upc", "ean", "isbn", "gtin", "asin", "epid", "sku",
    "california prop 65 warning", "prop 65", "custom bundle", "bundle description",
    "modified item", "modification description", "non-domestic product",
    "unit quantity", "unit type", "personalize", "personalization instructions",
    "country/region of manufacture", "country of origin", "manufacturer warranty",
    "fcc id", "rohs", "ce mark", "package height", "package width",
    "package length", "package depth", "package weight", "package dimensions",
    "shipping weight", "gross weight",
}

MARKETPLACE_CURRENCY_MAP = {
    "EBAY_US": "USD",
    "EBAY_GB": "GBP",
    "EBAY_DE": "EUR",
    "EBAY_FR": "EUR",
    "EBAY_IT": "EUR",
    "EBAY_ES": "EUR",
    "EBAY_AU": "AUD",
    "EBAY_CA": "CAD",
}


def marketplace_currency(marketplace_id: Optional[str]) -> str:
    return MARKETPLACE_CURRENCY_MAP.get(str(marketplace_id or "EBAY_US").upper(), "USD")


def currency_symbol(currency: Optional[str]) -> str:
    symbols = {"USD": "$", "GBP": "£", "EUR": "€", "CAD": "CA$", "AUD": "A$"}
    return symbols.get(str(currency or "USD").upper(), f"{str(currency or 'USD').upper()} ")


@dataclass
class CatalogIntelligence:
    query: str
    category_id: Optional[str] = None
    category_name: Optional[str] = None
    marketplace_id: str = "EBAY_US"
    currency: str = "USD"
    source: str = "empty"  # "redis" | "db" | "live_ebay" | "partial_db" | "empty"
    taxonomy_aspects: List[Dict[str, Any]] = field(default_factory=list)
    category_taxonomy: Dict[str, List[str]] = field(default_factory=dict)
    aspect_distributions: Dict[str, Dict[str, int]] = field(default_factory=dict)
    popular_brands: List[str] = field(default_factory=list)
    condition_distribution: Dict[str, int] = field(default_factory=dict)
    buying_option_distribution: Dict[str, int] = field(default_factory=dict)
    category_clusters: List[Dict[str, Any]] = field(default_factory=list)
    toggle_filters: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    price_stats: Dict[str, Any] = field(default_factory=dict)
    sample_items: List[Dict[str, Any]] = field(default_factory=list)
    total_listings: int = 0
    user_preferences: Dict[str, Any] = field(default_factory=dict)
    fetched_at: Optional[float] = None
    source_task_id: Optional[str] = None
    evidence_scope: str = "shared_catalog"

    @property
    def available_filters(self) -> Dict[str, Any]:
        """Unified dynamic schema of ALL filter families discovered for this product/category.
        Explicitly distinguishes sampled observations from global eBay availability.
        """
        return {
            "schema_version": INTEL_SCHEMA_VERSION,
            "availability_scope": "observed_in_sample",
            "sample_size": len(self.sample_items),
            "note": "Filters observed in sampled listings/refinements; absence from sample does not imply global unavailability on eBay.",
            "aspect_filters": self.aspect_distributions,
            "condition_filters": self.condition_distribution,
            "buying_option_filters": self.buying_option_distribution,
            "category_clusters": self.category_clusters,
            "toggle_filters": self.toggle_filters,
            "price_stats": self.price_stats,
        }

    def ground_user_reply_to_filters(self, user_text: str) -> Dict[str, Any]:
        """Confidence-aware dynamic grounding of a user's reply against discovered DB/eBay filter families.
        Detects ambiguous cross-aspect matches and flags needs_clarification instead of guessing.
        Zero hardcoded category/brand/color/spec dictionaries.
        """
        import re as _re

        text_low = " ".join(str(user_text or "").lower().split())
        if not text_low:
            return {
                "aspect_filters": {},
                "conditions": [],
                "buying_options": [],
                "toggles": {},
                "ambiguous": [],
                "needs_clarification": False,
                "confidence": 0.0,
            }

        grounded: Dict[str, Any] = {
            "aspect_filters": {},
            "conditions": [],
            "buying_options": [],
            "toggles": {},
            "ambiguous": [],
            "needs_clarification": False,
            "confidence": 0.0,
        }

        # 1. Dynamic aspect value grounding with cross-aspect ambiguity detection
        all_aspects: Dict[str, List[str]] = {}
        for aname, dist in (self.aspect_distributions or {}).items():
            if isinstance(dist, dict):
                all_aspects[aname] = list(dist.keys())
            elif isinstance(dist, list):
                all_aspects[aname] = [str(v) for v in dist]
        for aname, vals in (self.category_taxonomy or {}).items():
            if aname not in all_aspects and isinstance(vals, list):
                all_aspects[aname] = [str(v) for v in vals[:30]]

        # Map each matched value to all candidate aspects that contain it
        val_hits: Dict[str, List[tuple[str, str]]] = {}
        for aname, vals in all_aspects.items():
            if str(aname).strip().lower() in ADMIN_NOISE_ASPECTS:
                continue
            for val in vals:
                v_clean = str(val or "").strip()
                if len(v_clean) < 2 or v_clean.lower() in {"yes", "no", "unbranded", "does not apply", "not specified"}:
                    continue
                if _re.search(rf"(?<!\w){_re.escape(v_clean.lower())}(?!\w)", text_low):
                    val_hits.setdefault(v_clean.lower(), []).append((aname, v_clean))

        unambiguous_count = 0
        for v_low, hits in val_hits.items():
            unique_aspects = list(dict.fromkeys(a for a, _ in hits))
            if len(unique_aspects) == 1:
                aname, v_clean = hits[0]
                grounded["aspect_filters"].setdefault(aname, [])
                if v_clean not in grounded["aspect_filters"][aname]:
                    grounded["aspect_filters"][aname].append(v_clean)
                    unambiguous_count += 1
            else:
                # Check if user explicitly named one of the candidate aspects (full name or key token like "ram", "ssd", "screen")
                explicit_aspect = next(
                    (a for a in unique_aspects if _re.search(rf"(?<!\w){_re.escape(a.lower())}(?!\w)", text_low)),
                    None,
                )
                if not explicit_aspect:
                    _generic_asp_words = {"size", "capacity", "type", "speed", "included", "for", "of", "max", "maximum", "minimum"}
                    token_matches = []
                    for a in unique_aspects:
                        a_tokens = [t for t in _re.findall(r"[a-z0-9]+", a.lower()) if len(t) >= 2 and t not in _generic_asp_words]
                        if any(_re.search(rf"(?<!\w){_re.escape(t)}(?!\w)", text_low) for t in a_tokens):
                            token_matches.append(a)
                    if len(token_matches) == 1:
                        explicit_aspect = token_matches[0]
                if explicit_aspect:
                    v_clean = next(v for a, v in hits if a == explicit_aspect)
                    grounded["aspect_filters"].setdefault(explicit_aspect, [])
                    if v_clean not in grounded["aspect_filters"][explicit_aspect]:
                        grounded["aspect_filters"][explicit_aspect].append(v_clean)
                        unambiguous_count += 1
                else:
                    # Ambiguous across multiple aspects -> flag for clarification instead of guessing!
                    grounded["ambiguous"].append({
                        "value": hits[0][1],
                        "candidate_aspects": unique_aspects,
                    })
                    grounded["needs_clarification"] = True

        # 2. Dynamic condition grounding against actually available conditions
        for cond_name in (self.condition_distribution or {}).keys():
            c_low = str(cond_name).strip().lower()
            if c_low and _re.search(rf"(?<!\w){_re.escape(c_low)}(?!\w)", text_low):
                grounded["conditions"].append(cond_name)
                unambiguous_count += 1

        # 3. Dynamic buying option grounding (FIXED_PRICE, AUCTION, BEST_OFFER)
        bo_aliases = {
            "FIXED_PRICE": ("buy it now", "fixed price"),
            "AUCTION": ("auction", "bid", "bidding"),
            "BEST_OFFER": ("best offer", "make offer", "obo"),
        }
        for bo_key in (self.buying_option_distribution or {}).keys():
            aliases = bo_aliases.get(str(bo_key).upper(), (str(bo_key).lower().replace("_", " "),))
            if any(_re.search(rf"\b{_re.escape(a)}\b", text_low) for a in aliases):
                grounded["buying_options"].append(str(bo_key).upper())
                unambiguous_count += 1

        # 4. Universal eBay toggle grounding (absence in a 20-item sample does NOT block user's toggle request;
        # we still record whether it was observed in the sample)
        toggle_patterns = {
            "free_shipping": r"\bfree\s+(?:shipping|delivery|postage)\b",
            "free_returns": r"\bfree\s+returns?\b",
            "returns_accepted": r"\breturns?\s+accepted\b",
            "local_pickup": r"\blocal\s+pickup\b",
            "top_rated_seller": r"\btop[- ]rated(?:\s+seller)?\b",
        }
        for tkey, pat in toggle_patterns.items():
            if _re.search(pat, text_low):
                grounded["toggles"][tkey] = True
                unambiguous_count += 1

        # Compute overall grounding confidence
        total_signals = unambiguous_count + len(grounded["ambiguous"])
        if total_signals == 0:
            grounded["confidence"] = 0.0
        elif grounded["needs_clarification"]:
            grounded["confidence"] = round(max(0.35, unambiguous_count / (total_signals + 1.0)), 2)
        else:
            grounded["confidence"] = round(min(0.98, 0.75 + 0.06 * unambiguous_count), 2)

        return grounded

    def top_guiding_aspects(self, max_aspects: int = 4, max_values: int = 5) -> List[Dict[str, Any]]:
        """Select highest-information buyer-facing aspects strictly from real DB/taxonomy data."""
        ranked: List[Dict[str, Any]] = []
        seen_norm: set[str] = set()

        # 1. Prioritize aspects with actual live item distributions (real inventory evidence)
        for asp_name, dist in (self.aspect_distributions or {}).items():
            norm = str(asp_name or "").strip().lower()
            if not norm or norm in ADMIN_NOISE_ASPECTS or norm in seen_norm:
                continue
            if isinstance(dist, dict):
                clean_vals = [
                    (str(k).strip(), int(v))
                    for k, v in dist.items()
                    if str(k).strip() and str(k).strip().lower() not in {"does not apply", "not specified", "n/a", "unknown"}
                ]
                clean_vals.sort(key=lambda kv: -kv[1])
                if len(clean_vals) >= 2:
                    seen_norm.add(norm)
                    ranked.append({
                        "name": str(asp_name).strip(),
                        "values": [k for k, _ in clean_vals[:max_values]],
                        "value_counts": dict(clean_vals[:max_values]),
                        "coverage": sum(v for _, v in clean_vals),
                        "source": "inventory_distribution",
                    })
            elif isinstance(dist, list):
                clean_list = [
                    str(v).strip() for v in dist
                    if str(v).strip() and str(v).strip().lower() not in {"does not apply", "not specified", "n/a", "unknown"}
                ]
                if len(clean_list) >= 2:
                    seen_norm.add(norm)
                    ranked.append({
                        "name": str(asp_name).strip(),
                        "values": clean_list[:max_values],
                        "value_counts": {},
                        "coverage": len(clean_list),
                        "source": "inventory_distribution",
                    })

        ranked.sort(key=lambda x: (-x["coverage"], -len(x["values"])))

        # 2. Supplement from official eBay taxonomy aspects if fewer than max_aspects
        if len(ranked) < max_aspects and self.taxonomy_aspects:
            from artemis.ai.attribute_relevance import AttributeRelevanceEngine
            _prod_ctx = str(self.query or self.category_name or "")
            _cat_ctx = str(self.category_name or "")
            _is_media_cat = bool(
                any(k in (_prod_ctx + " " + _cat_ctx).lower() for k in ("book", "magazine", "comic", "novel", "dvd", "cd", "vinyl", "music", "movie"))
            )
            _MEDIA_ONLY_ASPECTS = {"author", "book title", "publisher", "narrative type", "language", "artist", "record label", "release title"}
            for asp in self.taxonomy_aspects:
                if not isinstance(asp, dict):
                    continue
                name = str(asp.get("localizedAspectName") or asp.get("name") or "").strip()
                norm = name.lower()
                if not norm or norm in ADMIN_NOISE_ASPECTS or norm in seen_norm:
                    continue
                if norm in _MEDIA_ONLY_ASPECTS and not _is_media_cat:
                    continue
                rel_score = AttributeRelevanceEngine.calculate_relevance(
                    name,
                    product=_prod_ctx,
                    category_id=self.category_id,
                    category_name=_cat_ctx,
                    taxonomy_aspects=self.taxonomy_aspects,
                )
                if rel_score < 0.30:
                    continue
                constraint = asp.get("aspectConstraint") or {}
                usage = str(constraint.get("aspectUsage") or "").upper()
                vals = [
                    str(v.get("localizedValue")).strip()
                    for v in (asp.get("aspectValues") or [])
                    if isinstance(v, dict) and v.get("localizedValue")
                    and str(v.get("localizedValue")).strip().lower() not in {"does not apply", "not specified"}
                ]
                seen_norm.add(norm)
                ranked.append({
                    "name": name,
                    "values": vals[:max_values],
                    "value_counts": {},
                    "coverage": 1 if usage == "RECOMMENDED" else 0,
                    "source": "taxonomy",
                })
                if len(ranked) >= max_aspects:
                    break

        return ranked[:max_aspects]

    def price_quartile_chips(self) -> List[str]:
        """Generate budget chips strictly from real observed DB/market price quartiles."""
        ps = self.price_stats or {}
        sym = currency_symbol(ps.get("currency") or self.currency)
        p25 = ps.get("p25")
        med = ps.get("median")
        p75 = ps.get("p75")
        if p25 and med and p75 and p75 > p25:
            b1 = max(10, int(round(p25 / 5.0) * 5))
            b2 = max(b1 + 10, int(round(med / 5.0) * 5))
            b3 = max(b2 + 10, int(round(p75 / 5.0) * 5))
            return [
                f"Under {sym}{b1}",
                f"{sym}{b1} - {sym}{b2}",
                f"{sym}{b2} - {sym}{b3}",
                f"{sym}{b3}+",
            ]
        return []

    def to_search_evidence_dict(self) -> Dict[str, Any]:
        """Compatible projection for active_state['search_evidence'] (both 'aspects' and 'aspect_distributions')."""
        return {
            "query": self.query,
            "category_id": self.category_id,
            "category_name": self.category_name,
            "items": self.sample_items,
            "cached_items": self.sample_items,
            "raw_count": self.total_listings or len(self.sample_items),
            "verified_count": len(self.sample_items),
            "aspects": self.aspect_distributions,
            "aspect_distributions": self.aspect_distributions,
            "popular_brands": self.popular_brands,
            "condition_distribution": self.condition_distribution,
            "buying_option_distribution": self.buying_option_distribution,
            "category_clusters": self.category_clusters,
            "toggle_filters": self.toggle_filters,
            "available_filters": self.available_filters,
            "price_histogram": self.price_stats,
            "price_stats": self.price_stats,
            "currency": self.currency,
            "source": self.source,
            "evidence_scope": self.evidence_scope,
            "source_task_id": self.source_task_id,
            "source_fetched_at": self.fetched_at,
            "fetched_at": self.fetched_at,
            "timestamp": self.fetched_at,
        }

    def to_prompt_summary(self) -> Dict[str, Any]:
        """Compact JSON-safe summary for LLM prompts (never dumps raw full item payloads)."""
        return {
            "query": self.query,
            "category_id": self.category_id,
            "category_name": self.category_name,
            "source": self.source,
            "currency": self.currency,
            "total_listings": self.total_listings or len(self.sample_items),
            "price_stats": self.price_stats,
            "popular_brands": self.popular_brands[:6],
            "conditions": self.condition_distribution,
            "buying_options": self.buying_option_distribution,
            "category_clusters": self.category_clusters[:5],
            "toggle_filters": self.toggle_filters,
            "top_aspects": self.top_guiding_aspects(max_aspects=5, max_values=6),
            "user_preferences": self.user_preferences,
        }


class CatalogIntelligenceService:
    """Single DB/Redis-first read-back and write-through service for product intelligence."""

    @staticmethod
    def _cache_key(
        query: str,
        category_id: Optional[str],
        marketplace_id: str,
        currency: Optional[str] = None,
        locale: Optional[str] = None,
    ) -> str:
        """Isolated cache key scoped by schema version, marketplace, category, currency, locale, and normalized query."""
        norm_q = " ".join(str(query or "").lower().split())
        curr = str(currency or marketplace_currency(marketplace_id)).upper()
        loc = str(locale or "").strip().lower()
        raw = f"{INTEL_SCHEMA_VERSION}:{marketplace_id.upper()}:{category_id or ''}:{curr}:{loc}:{norm_q}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _extract_item_stats(
        items: List[Dict[str, Any]],
        refinements: Optional[Dict[str, Any]] = None,
        marketplace_id: str = "EBAY_US",
    ) -> Dict[str, Any]:
        prices: List[float] = []
        detected_currency: Optional[str] = None
        brand_counts: Counter = Counter()
        cond_counts: Counter = Counter()
        buying_opt_counts: Counter = Counter()
        category_clusters: List[Dict[str, Any]] = []
        toggle_counts: Counter = Counter()
        aspect_counts: Dict[str, Counter] = {}

        # Merge eBay Browse API refinement distributions first (highest fidelity)
        ref = refinements or {}
        # Support both raw Browse API keys (aspectDistributions) and BrowseClient.parse_refinements keys (aspect_refinements)
        for dist in (ref.get("aspectDistributions") or []):
            if not isinstance(dist, dict):
                continue
            aname = str(dist.get("localizedAspectName") or "").strip()
            if not aname or aname.lower() in ADMIN_NOISE_ASPECTS:
                continue
            bucket = aspect_counts.setdefault(aname, Counter())
            for vd in (dist.get("aspectValueDistributions") or []):
                if isinstance(vd, dict) and vd.get("localizedAspectValue"):
                    val = str(vd["localizedAspectValue"]).strip()
                    cnt = int(vd.get("matchCount") or 1)
                    bucket[val] += cnt
                    if aname.lower() == "brand":
                        brand_counts[val] += cnt

        for map_key in ("aspect_refinements", "aspects"):
            raw_aspects = ref.get(map_key)
            if isinstance(raw_aspects, dict):
                for aname, vals in raw_aspects.items():
                    if not aname or str(aname).lower() in ADMIN_NOISE_ASPECTS:
                        continue
                    bucket = aspect_counts.setdefault(str(aname).strip(), Counter())
                    if isinstance(vals, dict):
                        for vk, vc in vals.items():
                            cnt = int(vc or 1)
                            bucket[str(vk).strip()] += cnt
                            if str(aname).strip().lower() == "brand":
                                brand_counts[str(vk).strip()] += cnt
                    elif isinstance(vals, list):
                        for vk in vals:
                            bucket[str(vk).strip()] += 1

        # Condition refinements from Browse API
        for cname, ccnt in (ref.get("condition_refinements") or {}).items():
            if cname:
                cond_counts[str(cname).strip()] += int(ccnt or 1)
        for cdist in (ref.get("conditionDistributions") or []):
            if isinstance(cdist, dict) and cdist.get("condition"):
                cond_counts[str(cdist["condition"]).strip()] += int(cdist.get("matchCount") or 1)

        # Buying option refinements from Browse API (FIXED_PRICE, AUCTION, BEST_OFFER)
        for boname, bocnt in (ref.get("buying_option_refinements") or {}).items():
            if boname:
                buying_opt_counts[str(boname).strip().upper()] += int(bocnt or 1)
        for bdist in (ref.get("buyingOptionDistributions") or []):
            if isinstance(bdist, dict) and bdist.get("buyingOption"):
                buying_opt_counts[str(bdist["buyingOption"]).strip().upper()] += int(bdist.get("matchCount") or 1)

        # Category refinements from Browse API
        for cat_ref in (ref.get("category_refinements") or ref.get("categoryDistributions") or []):
            if isinstance(cat_ref, dict) and (cat_ref.get("categoryId") or cat_ref.get("category_id")):
                category_clusters.append({
                    "category_id": str(cat_ref.get("categoryId") or cat_ref.get("category_id")),
                    "category_name": str(cat_ref.get("categoryName") or cat_ref.get("category_name") or ""),
                    "count": int(cat_ref.get("matchCount") or cat_ref.get("count") or 0),
                })
        category_clusters.sort(key=lambda c: -c["count"])

        # Track which dimensions already have population counts from Browse API refinements
        # so we NEVER double-count by adding sampled items on top of Browse refinements.
        has_ref_conds = bool(cond_counts)
        has_ref_buying_opts = bool(buying_opt_counts)
        has_ref_brands = bool(brand_counts)
        ref_aspect_names = {k.lower() for k in aspect_counts.keys()}

        for it in items or []:
            if not isinstance(it, dict):
                continue
            p = it.get("price")
            p_val: Optional[float] = None
            if isinstance(p, dict):
                if not detected_currency and p.get("currency"):
                    detected_currency = str(p["currency"]).upper()
                try:
                    p_val = float(p.get("value"))
                except (TypeError, ValueError):
                    p_val = None
            elif isinstance(p, (int, float)):
                p_val = float(p)
            if p_val is not None and p_val > 0:
                prices.append(p_val)

            if not has_ref_conds:
                cond = it.get("condition")
                if cond and str(cond).strip().lower() not in {"none", "null", "unknown"}:
                    cond_counts[str(cond).strip()] += 1

            for bo in (it.get("buyingOptions") or []):
                if bo:
                    bo_up = str(bo).strip().upper()
                    if not has_ref_buying_opts:
                        buying_opt_counts[bo_up] += 1
                    if bo_up == "BEST_OFFER":
                        toggle_counts["best_offer"] += 1

            # Dynamic toggle availability from actual live listing telemetry (sampled)
            ship_opts = it.get("shippingOptions") or []
            if any(
                isinstance(opt, dict) and (
                    str((opt.get("shippingCost") or {}).get("value", "")).strip() in {"0", "0.0", "0.00"}
                    or opt.get("shippingCostType") == "FREE"
                )
                for opt in ship_opts
            ):
                toggle_counts["free_shipping"] += 1
            if any(isinstance(po, dict) and po.get("pickupLocationType") for po in (it.get("pickupOptions") or [])):
                toggle_counts["local_pickup"] += 1
            ret_terms = it.get("returnTerms") or {}
            if isinstance(ret_terms, dict) and ret_terms.get("returnsAccepted"):
                toggle_counts["returns_accepted"] += 1
                if str(ret_terms.get("returnShippingCostPayer") or "").upper() == "SELLER":
                    toggle_counts["free_returns"] += 1
            if it.get("topRatedBuyingExperience"):
                toggle_counts["top_rated_seller"] += 1

            # Only count item aspects for aspects NOT already populated by Browse refinements
            for a in (it.get("localizedAspects") or []):
                if isinstance(a, dict) and a.get("name") and a.get("value"):
                    aname = str(a["name"]).strip()
                    aval = str(a["value"]).strip()
                    a_low = aname.lower()
                    if a_low not in ADMIN_NOISE_ASPECTS:
                        if a_low not in ref_aspect_names:
                            aspect_counts.setdefault(aname, Counter())[aval] += 1
                        if a_low == "brand" and not has_ref_brands:
                            brand_counts[aval] += 1
            for aname, avals in (it.get("aspects") or {}).items():
                a_low = str(aname).lower()
                if a_low in ADMIN_NOISE_ASPECTS:
                    continue
                val_list = avals if isinstance(avals, list) else [avals]
                for av in val_list:
                    if av:
                        if a_low not in ref_aspect_names:
                            aspect_counts.setdefault(str(aname).strip(), Counter())[str(av).strip()] += 1
                        if a_low == "brand" and not has_ref_brands:
                            brand_counts[str(av).strip()] += 1

        prices.sort()
        curr = detected_currency or marketplace_currency(marketplace_id)
        price_stats: Dict[str, Any] = {
            "currency": curr,
            "count": len(prices),
            "sample_size": len(items or []),
            "scope": "sampled_listings",
        }
        if prices:
            n = len(prices)
            price_stats.update({
                "min": round(prices[0], 2),
                "p25": round(prices[max(0, int(n * 0.25) - 1)], 2),
                "median": round(statistics.median(prices), 2),
                "p75": round(prices[min(n - 1, int(n * 0.75))], 2),
                "max": round(prices[-1], 2),
            })

        total_items = max(len(items or []), 1)
        toggle_filters = {
            tkey: {
                "available_count": int(cnt),
                "ratio": round(cnt / total_items, 2),
            }
            for tkey, cnt in toggle_counts.items()
            if cnt > 0
        }

        return {
            "aspect_distributions": {k: dict(v.most_common(12)) for k, v in aspect_counts.items() if v},
            "popular_brands": [
                b for b, _ in brand_counts.most_common(16)
                if str(b).strip().lower() not in {"not specified", "unbranded", "does not apply", "n/a", "unknown"}
            ][:8],
            "condition_distribution": dict(cond_counts.most_common(6)),
            "buying_option_distribution": dict(buying_opt_counts.most_common(6)),
            "category_clusters": category_clusters[:8],
            "toggle_filters": toggle_filters,
            "price_stats": price_stats,
            "currency": curr,
        }

    @classmethod
    async def gather_product_intelligence(
        cls,
        *,
        query: str,
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
        marketplace_id: Optional[str] = None,
        user_id: Optional[str] = None,
        task_id: Optional[str] = None,
        intent_id: Optional[str] = None,
        allow_live_fetch: bool = True,
    ) -> CatalogIntelligence:
        """Read-first from Redis -> DB; write-through from live eBay API on miss."""
        from artemis.memory.database import db_manager

        mkt = str(marketplace_id or getattr(settings, "EBAY_MARKETPLACE", "EBAY_US") or "EBAY_US").upper()
        curr = marketplace_currency(mkt)
        intel = CatalogIntelligence(
            query=str(query or "").strip(),
            category_id=str(category_id) if category_id else None,
            category_name=category_name,
            marketplace_id=mkt,
            currency=curr,
        )

        store = getattr(db_manager, "memory_store", None)
        ckey = cls._cache_key(intel.query, intel.category_id, mkt, currency=curr)

        # 1. Load active long-term user preferences from DB
        if user_id and store is not None:
            try:
                prefs = store.get_active_preferences(user_id)
                if isinstance(prefs, list):
                    intel.user_preferences = {
                        str(p.get("preference_key")): p.get("preference_value")
                        for p in prefs
                        if isinstance(p, dict) and p.get("preference_key")
                    }
                elif isinstance(prefs, dict):
                    intel.user_preferences = dict(prefs)
            except Exception as exc:
                logger.debug(f"User preference read notice: {exc}")

        # 2. Check Redis / DB unified catalog intelligence cache first
        if store is not None:
            try:
                cached = store.cache_get("catalog:intel", ckey)
                if isinstance(cached, dict) and (cached.get("aspect_distributions") or cached.get("taxonomy_aspects") or cached.get("sample_items")):
                    intel.source = "redis" if (store._cache_backend() and store._cache_backend().is_redis_available) else "db"
                    intel.category_id = cached.get("category_id") or intel.category_id
                    intel.category_name = cached.get("category_name") or intel.category_name
                    intel.taxonomy_aspects = cached.get("taxonomy_aspects") or []
                    intel.category_taxonomy = cached.get("category_taxonomy") or {}
                    intel.aspect_distributions = cached.get("aspect_distributions") or {}
                    intel.popular_brands = cached.get("popular_brands") or []
                    intel.condition_distribution = cached.get("condition_distribution") or {}
                    intel.buying_option_distribution = cached.get("buying_option_distribution") or {}
                    intel.category_clusters = cached.get("category_clusters") or []
                    intel.toggle_filters = cached.get("toggle_filters") or {}
                    intel.price_stats = cached.get("price_stats") or {}
                    intel.sample_items = cached.get("sample_items") or []
                    intel.total_listings = int(cached.get("total_listings") or len(intel.sample_items))
                    intel.currency = cached.get("currency") or curr
                    _cached_ts = cached.get("source_fetched_at") or cached.get("fetched_at")
                    intel.fetched_at = float(_cached_ts) if _cached_ts is not None else None
                    intel.source_task_id = cached.get("source_task_id")
                    intel.evidence_scope = "shared_catalog"
                    return intel
            except Exception as exc:
                logger.debug(f"Catalog intel cache read notice: {exc}")

        # 3. Read taxonomy_cache directly from DB for this category_id
        if intel.category_id and store is not None:
            try:
                tax = store.get_taxonomy(mkt, str(intel.category_id))
                if isinstance(tax, list) and tax:
                    intel.taxonomy_aspects = tax
                    intel.category_taxonomy = {
                        str(a.get("localizedAspectName")): [
                            str(v.get("localizedValue"))
                            for v in (a.get("aspectValues") or [])
                            if isinstance(v, dict) and v.get("localizedValue")
                        ]
                        for a in tax
                        if isinstance(a, dict) and a.get("localizedAspectName")
                    }
                    intel.source = "db"
            except Exception as exc:
                logger.debug(f"Taxonomy DB cache read notice: {exc}")

        # 4. Read historical DB search_evidence / intent_search_evidence for this task or intent
        db_ev: Optional[Dict[str, Any]] = None
        if intent_id:
            try:
                db_ev = db_manager.get_search_evidence(intent_id)
            except Exception:
                db_ev = None
        if not db_ev and task_id and store is not None:
            try:
                db_ev = store.get_latest_evidence(task_id)
            except Exception:
                db_ev = None

        if isinstance(db_ev, dict) and (db_ev.get("aspect_distributions") or db_ev.get("cached_items")):
            intel.aspect_distributions = db_ev.get("aspect_distributions") or db_ev.get("aspects") or {}
            intel.popular_brands = db_ev.get("popular_brands") or []
            intel.price_stats = db_ev.get("price_histogram") or db_ev.get("price_stats") or {}
            intel.sample_items = (db_ev.get("cached_items") or db_ev.get("items") or [])[:20]
            intel.total_listings = len(db_ev.get("cached_items") or db_ev.get("items") or [])
            if intel.sample_items and not intel.price_stats.get("median"):
                derived = cls._extract_item_stats(intel.sample_items, marketplace_id=mkt)
                intel.price_stats = derived["price_stats"]
                intel.condition_distribution = derived["condition_distribution"]
                if not intel.aspect_distributions:
                    intel.aspect_distributions = derived["aspect_distributions"]
                if not intel.popular_brands:
                    intel.popular_brands = derived["popular_brands"]
            intel.source = "db"
            _db_ts = db_ev.get("source_fetched_at") or db_ev.get("fetched_at") or db_ev.get("timestamp")
            intel.fetched_at = float(_db_ts) if _db_ts is not None else None
            intel.source_task_id = task_id

        # 5. Live eBay write-through only on cache miss when allowed and credentials exist
        needs_live_market = not intel.aspect_distributions and not intel.sample_items
        if allow_live_fetch and needs_live_market and intel.query and settings.has_ebay_credentials:
            try:
                from artemis.ebay.client import ebay_client

                prelim_res = await ebay_client.search({
                    "search_query": intel.query,
                    "category_id": intel.category_id,
                    "marketplace": mkt,
                    "limit": 20,
                })
                if isinstance(prelim_res, dict) and (prelim_res.get("items") or prelim_res.get("refinements")):
                    items = prelim_res.get("items") or []
                    derived = cls._extract_item_stats(
                        items,
                        refinements=prelim_res.get("refinements"),
                        marketplace_id=mkt,
                    )
                    intel.aspect_distributions = derived["aspect_distributions"]
                    intel.popular_brands = derived["popular_brands"]
                    intel.condition_distribution = derived["condition_distribution"]
                    intel.buying_option_distribution = derived["buying_option_distribution"]
                    intel.category_clusters = derived["category_clusters"]
                    intel.toggle_filters = derived["toggle_filters"]
                    intel.price_stats = derived["price_stats"]
                    intel.currency = derived["currency"]
                    intel.sample_items = items[:20]
                    intel.total_listings = int(prelim_res.get("total") or prelim_res.get("raw_count") or len(items))
                    intel.source = "live_ebay"
                    intel.fetched_at = time.time()
                    intel.source_task_id = task_id
            except Exception as exc:
                logger.debug(f"Live catalog intelligence fetch notice: {exc}")

        # 6. Write-through to Redis + DB cache so subsequent turns & users hit cache immediately
        if store is not None and (intel.aspect_distributions or intel.taxonomy_aspects or intel.sample_items):
            try:
                store.cache_put(
                    "catalog:intel",
                    ckey,
                    {
                        "category_id": intel.category_id,
                        "category_name": intel.category_name,
                        "taxonomy_aspects": intel.taxonomy_aspects[:40],
                        "category_taxonomy": intel.category_taxonomy,
                        "aspect_distributions": intel.aspect_distributions,
                        "popular_brands": intel.popular_brands,
                        "condition_distribution": intel.condition_distribution,
                        "buying_option_distribution": intel.buying_option_distribution,
                        "category_clusters": intel.category_clusters,
                        "toggle_filters": intel.toggle_filters,
                        "price_stats": intel.price_stats,
                        "sample_items": intel.sample_items[:15],
                        "total_listings": intel.total_listings,
                        "currency": intel.currency,
                        "source_fetched_at": intel.fetched_at,
                        "fetched_at": intel.fetched_at,
                        "source_task_id": intel.source_task_id,
                        "evidence_scope": "shared_catalog",
                    },
                    ttl_seconds=DEFAULT_INTEL_TTL_SECONDS,
                )
            except Exception as exc:
                logger.debug(f"Catalog intel cache write notice: {exc}")

        return intel
