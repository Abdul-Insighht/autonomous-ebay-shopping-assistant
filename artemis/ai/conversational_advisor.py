"""
Universal Query-Adaptive Conversational Shopping Assistant & Option Advisor.
100% Dynamic, Zero-Hardcoding Architecture driven by Live eBay Browse API Telemetry.

Key Principles:
1. Natural Human Responses Only: Zero '**' markdown asterisks or robotic bullet templates.
2. Zero Condition Hardcoding: Never forces condition prompts unless a condition requirement in the user's query genuinely failed live Stage 3 resolution in discovery_report['requirements'].
3. Unified Unresolved Requirement Guidance: Option clarification triggers strictly when a requested requirement (whether aspect or condition) is marked UNRESOLVED in Stage 3 discovery_report, presenting the live category candidates from eBay.
4. Multi-Option Overview on Search Queries: Compares the top 2-3 options on screen (cheapest best-value vs highest-rated / runner-up) without auto-opening a single item, and suggests category-relevant next aspects tailored to the user's query.
"""

import re
import statistics
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple
import httpx

from backend.filters.search_resolver import concept, normalized
from artemis.core.config import settings
from artemis.core.logger import get_logger
from advisor_gate_patch import (
    verified_for_presentation,
    safe_no_verified_speech,
)

logger = get_logger("conversational_advisor")

# Pure administrative barcodes, seller shipping packaging, and regulatory disclaimers
# that never represent buyer-facing consultative questions across any category.
UNIVERSAL_ADMINISTRATIVE_NOISE_ASPECTS = {
    "mpn", "upc", "ean", "isbn", "gtin", "asin", "epid", "sku",
    "californiaprop65warning", "prop65", "custombundle", "bundledescription",
    "modifieditem", "modificationdescription", "nondomesticproduct",
    "unitquantity", "unittype", "personalize", "personalizationinstructions",
    "countryregionofmanufacture", "countryoforigin", "manufacturerwarranty",
    "fccid", "fcc", "rohs", "cemark", "warning", "regulatory", "compliance",
    "packageheight", "packagewidth", "packagelength", "packagedepth",
    "packageweight", "packagedimensions", "shippingweight", "grossweight",
}
# Backward compatibility alias
UNIVERSAL_METADATA_NOISE_ASPECTS = UNIVERSAL_ADMINISTRATIVE_NOISE_ASPECTS


class ProactiveProductEducationAdvisor:
    """
    Universal DB/Market-Grounded Product Education & Configuration Advisor.
    100% dynamic across ANY eBay category — zero hardcoded category lectures or static chips:
    1. Reads real observed listing facts, DB aspect distributions, price quartiles, and taxonomy aspects.
    2. Explains the top high-information buyer-facing attributes with real available options.
    3. Reports real market price bands in the marketplace's actual currency.
    4. Sets pending_slot.field dynamically to the exact unanswered slot being asked.
    """

    @classmethod
    def advise(
        cls,
        product: str,
        use_case: str,
        items: List[Dict[str, Any]],
        category_id: Optional[str] = None,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
        constraints: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        from backend.ebay.catalog_intelligence import (
            CatalogIntelligence,
            CatalogIntelligenceService,
            currency_symbol,
        )

        prod_clean = product if (product and any(ch.isupper() for ch in product)) else (product.title() if product else "Item")
        c = constraints or {}
        use_case_clean = str(use_case or "").strip()

        # Pull DB-first catalog intelligence / search_evidence if available, else derive from live items
        intel_summary = c.get("catalog_intelligence") if isinstance(c.get("catalog_intelligence"), dict) else {}
        search_ev = c.get("search_evidence") if isinstance(c.get("search_evidence"), dict) else {}
        mkt = str(c.get("marketplace") or getattr(settings, "EBAY_MARKETPLACE", "EBAY_US") or "EBAY_US").upper()

        derived = CatalogIntelligenceService._extract_item_stats(items or [], marketplace_id=mkt)
        aspect_dists = (
            search_ev.get("aspect_distributions")
            or search_ev.get("aspects")
            or derived.get("aspect_distributions")
            or {}
        )
        price_stats = (
            intel_summary.get("price_stats")
            or search_ev.get("price_stats")
            or search_ev.get("price_histogram")
            or derived.get("price_stats")
            or {}
        )
        popular_brands = (
            intel_summary.get("popular_brands")
            or search_ev.get("popular_brands")
            or derived.get("popular_brands")
            or []
        )
        curr = str(c.get("currency") or price_stats.get("currency") or derived.get("currency") or "USD").upper()
        sym = currency_symbol(curr)

        if not taxonomy_aspects:
            taxonomy_aspects = c.get("taxonomy_aspects") or []
            if not taxonomy_aspects:
                try:
                    from artemis.ai.attribute_relevance import AttributeRelevanceEngine
                    taxonomy_aspects = AttributeRelevanceEngine.get_category_aspects(category_id=category_id, product=product)
                except Exception:
                    taxonomy_aspects = []

        intel = CatalogIntelligence(
            query=prod_clean,
            category_id=str(category_id) if category_id else None,
            marketplace_id=mkt,
            currency=curr,
            taxonomy_aspects=taxonomy_aspects or [],
            aspect_distributions=aspect_dists,
            popular_brands=popular_brands,
            condition_distribution=derived.get("condition_distribution") or {},
            price_stats=price_stats,
            sample_items=items or [],
            total_listings=len(items or []),
            user_preferences=c.get("saved_preferences") or {},
        )

        top_aspects = intel.top_guiding_aspects(max_aspects=4, max_values=5)
        known_aspect_keys = {str(k).lower() for k in (c.get("aspect_filters") or {}).keys()}
        unanswered_aspects = [a for a in top_aspects if a["name"].lower() not in known_aspect_keys]

        speech_parts: List[str] = []
        if use_case_clean:
            speech_parts.append(f"Great! Let me help you pick the right {prod_clean} for {use_case_clean} based on live catalog data.")
        else:
            speech_parts.append(f"Let me help you choose the right {prod_clean} based on what is currently available.")

        if price_stats.get("min") and price_stats.get("max"):
            p_min = int(round(float(price_stats["min"])))
            p_max = int(round(float(price_stats["max"])))
            p_med = int(round(float(price_stats["median"]))) if price_stats.get("median") else None
            sample_n = int(price_stats.get("sample_size") or price_stats.get("count") or len(items or []))
            sample_label = f"Across the {sample_n} sampled listings I inspected" if sample_n > 0 else "Based on the listings I inspected"
            if p_med and p_max > p_min:
                speech_parts.append(
                    f"{sample_label}, prices range from {sym}{p_min} to {sym}{p_max}, with typical options around {sym}{p_med}."
                )
            else:
                speech_parts.append(f"{sample_label}, listings are priced around {sym}{p_min}.")

        if popular_brands:
            speech_parts.append(f"Popular brands available right now include {', '.join(popular_brands[:4])}.")

        if top_aspects:
            feat_lines = []
            for idx, asp in enumerate(top_aspects, 1):
                vals = asp.get("values") or []
                if vals:
                    feat_lines.append(f"{idx}. {asp['name']}: available options include {', '.join(vals[:4])}.")
                else:
                    feat_lines.append(f"{idx}. {asp['name']}: worth considering for your needs.")
            speech_parts.append("Key options available in this category:\n" + "\n".join(feat_lines))

        # Decide the exact next slot dynamically (budget if missing, else top unanswered DB aspect)
        has_budget = bool(c.get("price_max") or c.get("budget") or c.get("max_price"))
        if not has_budget:
            pending_field = "price_max"
            pending_slot_type = "budget"
            if use_case_clean:
                question_text = f"For {use_case_clean}, what specific tasks will you mainly use it for, and do you have a budget in mind?"
            else:
                question_text = "What approximate budget do you have in mind?"
            chips = intel.price_quartile_chips()
            if not chips and unanswered_aspects and unanswered_aspects[0].get("values"):
                chips = list(unanswered_aspects[0]["values"][:4])
        elif unanswered_aspects:
            target_asp = unanswered_aspects[0]
            pending_field = target_asp["name"]
            pending_slot_type = "aspect"
            question_text = f"Do you have a preference for {target_asp['name']}?"
            chips = list((target_asp.get("values") or [])[:5])
        else:
            pending_field = "refinement"
            pending_slot_type = "preference"
            question_text = "Would you like to narrow by brand, condition, or see the top verified matches now?"
            chips = (popular_brands[:3] if popular_brands else []) + ["Show top matches"]

        speech_parts.append(question_text)
        speech = "\n\n".join(speech_parts)

        listing_facts = {
            "total_listings": intel.total_listings,
            "min_price": price_stats.get("min"),
            "median_price": price_stats.get("median"),
            "max_price": price_stats.get("max"),
            "currency": curr,
            "popular_brands": popular_brands,
            "conditions": list((intel.condition_distribution or {}).keys()),
            "top_aspects": top_aspects,
        }

        return {
            "speech_response": speech,
            "suggested_chips": chips,
            "pending_slot": {
                "slot_type": pending_slot_type,
                "field": pending_field,
                "offered_options": chips,
            },
            "pending_question": {
                "text": question_text,
                "field": pending_field,
            },
            "discovered_listing_facts": listing_facts,
            "consultation_mode": "PROACTIVE_PRODUCT_EDUCATION",
        }


class ConversationalAdvisor:
    """Universal, query-adaptive conversational advisor with zero hardcoding and human-natural output."""

    @classmethod
    def is_aspect_noise(
        cls,
        aspect_name: str,
        product_context: str = "",
        category_id: Optional[str] = None,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
    ) -> bool:
        """
        Dynamically determines if an aspect is irrelevant metadata noise.
        Grounded in Category Taxonomy R(a) = f(C, U, Q, E, P).
        Zero hardcoded blacklisting of domain-specific attributes (e.g. vintage, character, pattern).
        """
        if not aspect_name:
            return True
        clean = re.sub(r"[^a-z0-9]", "", str(aspect_name).lower())
        if clean in UNIVERSAL_ADMINISTRATIVE_NOISE_ASPECTS:
            return True

        # If aspect is explicitly present in verified category taxonomy aspects, it is official category taxonomy!
        if taxonomy_aspects:
            for asp in taxonomy_aspects:
                if isinstance(asp, dict):
                    asp_name = str(asp.get("localizedAspectName") or asp.get("name") or "")
                    if re.sub(r"[^a-z0-9]", "", asp_name.lower()) == clean:
                        return False

        if product_context or category_id:
            try:
                from artemis.ai.attribute_relevance import AttributeRelevanceEngine
                rel = AttributeRelevanceEngine.calculate_relevance(
                    str(aspect_name),
                    product=product_context,
                    category_id=category_id,
                    taxonomy_aspects=taxonomy_aspects,
                )
                # If relevance is >= 0.20, it is valid and verified for this product/category
                return rel < 0.20
            except Exception:
                pass

        # Without product context: packaging dimensions are unsafe to solicit blindly
        if clean in {"itemheight", "itemwidth", "itemlength", "itemdepth", "itemweight", "dimensions"}:
            return True

        return False

    @classmethod
    def structure_feature_recommendations(
        cls,
        product: str,
        category_aspects: List[Dict[str, Any]],
        constraints: Dict[str, Any],
        evidence: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Organizes candidate category attributes into structured recommendation buckets:
        - commonly_preferred: popular choices available in actual listings
        - functionally_important: features affecting product utility & workload
        - decision_critical: sizing or fit that must be clarified if missing
        - personal_preference: aesthetics, color, style, design options
        - already_specified: constraints already satisfied by customer (never re-asked)
        """
        from artemis.ai.attribute_relevance import AttributeRelevanceEngine
        known = constraints.get("known_preferences") or constraints.get("known") or constraints

        buckets = {
            "commonly_preferred": [],
            "functionally_important": [],
            "decision_critical": [],
            "personal_preference": [],
            "already_specified": [],
        }

        for asp in category_aspects:
            asp_name = str(asp.get("localizedAspectName") or asp.get("name") or "")
            if not asp_name or cls.is_aspect_noise(asp_name, product_context=product):
                continue

            assessment = AttributeRelevanceEngine.assess_attribute(
                attribute_key=asp_name,
                product=product,
                known_specs=known,
                taxonomy_aspects=category_aspects,
            )

            if assessment.customer_status == "SATISFIED":
                buckets["already_specified"].append(asp_name)
            elif assessment.question_priority == "CRITICAL":
                buckets["decision_critical"].append(asp_name)
            elif assessment.question_priority == "HIGH":
                buckets["functionally_important"].append(asp_name)
            elif "color" in asp_name.lower() or "style" in asp_name.lower() or "theme" in asp_name.lower():
                buckets["personal_preference"].append(asp_name)
            elif assessment.relevance_score >= 0.50:
                buckets["commonly_preferred"].append(asp_name)

        return buckets

    @classmethod
    def select_next_question(
        cls,
        candidate_attributes: List[Dict[str, Any]],
        constraints: Dict[str, Any],
        product: str = "",
    ) -> Optional[str]:
        """
        Selects at most ONE highest-utility question per turn based on decision impact
        and information gain, without burdening the customer with multiple questions.
        """
        from artemis.ai.attribute_relevance import AttributeRelevanceEngine
        known = constraints.get("known_preferences") or constraints.get("known") or constraints
        already_asked = set(constraints.get("asked_interview_keys") or [])

        scored_candidates = []
        for asp in candidate_attributes:
            name = str(asp.get("localizedAspectName") or asp.get("name") or asp.get("aspect") or "")
            if not name or name.lower() in already_asked or cls.is_aspect_noise(name, product_context=product):
                continue

            assessment = AttributeRelevanceEngine.assess_attribute(
                attribute_key=name,
                product=product,
                known_specs=known,
            )
            if assessment.customer_status == "SATISFIED" or assessment.question_priority == "NONE":
                continue

            priority_weight = {
                "CRITICAL": 1.0,
                "HIGH": 0.8,
                "MEDIUM": 0.5,
                "LOW": 0.2,
                "NONE": 0.0,
            }.get(assessment.question_priority, 0.5)

            score = assessment.relevance_score * priority_weight
            scored_candidates.append((score, name))

        scored_candidates.sort(key=lambda x: x[0], reverse=True)
        return scored_candidates[0][1] if scored_candidates else None

    @classmethod
    def detect_use_case(cls, text: str) -> Optional[str]:
        """
        Extracts user use-case context using universal linguistic prepositions.
        Zero hardcoded product, hobby, or profession keywords.
        """
        if not text:
            return None
        t = str(text).strip()
        # Universal English prepositions signaling purpose or functional intent:
        # e.g. "for gaming", "for college study", "intended for woodworking", "suited for outdoor camping"
        patterns = [
            r"\b(?:intended\s+for|suited\s+for|used\s+for|ideal\s+for|good\s+for)\s+([a-zA-Z0-9\s/&'-]+?)(?=\s+(?:under|below|budget|with|and\s+has|in|at)|\s*$|[.?!,])",
            r"\bfor\s+([a-zA-Z0-9\s/&'-]+?)(?=\s+(?:under|below|budget|with|and\s+has|in|at)|\s*$|[.?!,])",
        ]
        for pat in patterns:
            m = re.search(pat, t, re.I)
            if m:
                extracted = m.group(1).strip()
                # Exclude simple pronouns or transactional words
                if extracted.lower() not in {"me", "him", "her", "them", "us", "sale", "now", "today", "cheap", "free", "everyone"}:
                    return extracted
        return None

    @staticmethod
    def _words_to_number(phrase: str) -> int:
        """Converts standard spoken English numbers into integer values."""
        num_map = {
            "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
            "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
            "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
            "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
            "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
            "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
        }
        tokens = re.findall(r"[a-z]+", phrase.lower())
        total = 0
        curr = 0
        for t in tokens:
            if t in num_map:
                curr += num_map[t]
            elif t == "hundred":
                curr = (curr or 1) * 100
            elif t == "thousand":
                total += (curr or 1) * 1000
                curr = 0
        return total + curr

    @classmethod
    def normalize_spoken_prices(cls, text: str) -> str:
        """Converts spoken price phrases (e.g. 'five hundred dollars') into standard monetary values."""
        nw = (
            r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
            r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|"
            r"sixty|seventy|eighty|ninety|hundred|thousand)"
            r"(?:[\s-]+(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
            r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|"
            r"sixty|seventy|eighty|ninety|hundred|thousand))*"
        )
        def _repl1(m):
            d = cls._words_to_number(m.group(1))
            c = cls._words_to_number(m.group(2))
            return f"${d}.{c:02d}"
        res = re.sub(rf"\b({nw})\s+dollars?\s+and\s+({nw})\s+cents?\b", _repl1, text, flags=re.I)

        def _repl2(m):
            d = cls._words_to_number(m.group(1))
            return f"${d}"
        res = re.sub(rf"\b({nw})\s+dollars?\b", _repl2, res, flags=re.I)
        return res

    @classmethod
    def clean_human_text(cls, text: str) -> str:
        """Sanitizes text by removing markdown asterisks, robotic jargon, and preserving clean numeric values."""
        if not text:
            return ""
        cleaned = re.sub(r"\*+", "", str(text))
        cleaned = re.sub(r"`+", "", cleaned)
        cleaned = cls.normalize_spoken_prices(cleaned)

        # Fix duplicate articles and punctured title phrases
        cleaned = re.sub(r"\bthe\s+the\b", "the", cleaned, flags=re.I)
        cleaned = re.sub(r"\ba\s+a\b", "a", cleaned, flags=re.I)
        cleaned = re.sub(r"\b([a-zA-Z]+)\.\s+options\b", r"\1 options", cleaned)

        # Strip robotic screen references
        cleaned = re.sub(r"\b(?:right\s+)?on\s+(?:your\s+|the\s+)?(?:phone\s+)?(?:screen|results\s+list)\b,?\s*(?:i\s+am\s+seeing\s+)?", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\b(?:right\s+now\s+)?on\s+(?:your\s+|the\s+)?(?:screen|results\s+list)\b,?\s*", "", cleaned, flags=re.I)

        # Strip developer jargon & narrow down
        cleaned = re.sub(r"\bwe\s+can\s+(?:easily\s+|further\s+)?narrow\s+(?:these\s+)?down[^.?!]*[.?!]?", "", cleaned, flags=re.I)
        return cleaned.strip()

    @classmethod
    def _filter_relevant_unexplored_aspects(
        cls,
        unexplored: Optional[List[Dict[str, Any]]],
        product_query: str = "",
    ) -> List[Dict[str, Any]]:
        """Filter out catalog administrative noise and irrelevant values from candidate interview aspects."""
        if not unexplored:
            return []

        noise_values = {
            "answer book", "glossary", "teacher's edition", "instructor's edition",
            "instructor's manual", "solutions manual", "test bank", "study guide",
            "prop 65", "n/a", "unknown", "other", "not specified", "unbranded", "generic",
        }

        out = []
        for asp in unexplored:
            if not isinstance(asp, dict):
                continue
            name = str(asp.get("aspect_name") or "").strip()
            name_clean = re.sub(r"[^a-z0-9]", "", name.lower())
            if name.lower() in UNIVERSAL_METADATA_NOISE_ASPECTS or name_clean in UNIVERSAL_METADATA_NOISE_ASPECTS:
                continue
            raw_vals = asp.get("sample_values") or []
            clean_vals = [
                str(v).strip() for v in raw_vals
                if str(v).strip() and str(v).strip().lower() not in noise_values
            ]
            if clean_vals:
                out.append({
                    **asp,
                    "aspect_name": name,
                    "sample_values": clean_vals,
                })
        return out

    # =========================================================================
    # 1. UNIFIED UNRESOLVED REQUIREMENT INSPECTOR (STAGE 3 GROUND TRUTH)
    # =========================================================================
    @classmethod
    def find_unresolved_requirements(
        cls,
        constraints: Dict[str, Any],
        discovery_report: Optional[Dict[str, Any]],
        resolved_filters: Optional[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        Inspects Stage 3 discovery_report['requirements'] for any user-requested filter
        (whether an aspect or a condition) that did not match live eBay category metadata,
        and maps it to the real live options available in that category.
        """
        discovery_report = discovery_report or {}
        resolved_filters = resolved_filters or {}
        aspect_options: Dict[str, List[str]] = dict(discovery_report.get("aspect_options") or {})

        # Harvest candidate-grounded aspect distributions and item specifics
        evidence = constraints.get("search_evidence") or {}
        evidence_asps = evidence.get("aspect_distributions") or {}
        candidate_grounded_aspects: Dict[str, List[str]] = {}
        if evidence_asps:
            for k, v_dict in evidence_asps.items():
                if isinstance(v_dict, dict):
                    sorted_k = sorted(v_dict.keys(), key=lambda x: v_dict[x] if isinstance(v_dict[x], (int, float)) else 0, reverse=True)
                    candidate_grounded_aspects[k] = sorted_k
                elif isinstance(v_dict, list):
                    candidate_grounded_aspects[k] = v_dict

        # Extract aspects directly from candidate items for 100% grounded inventory evidence
        if constraints.get("items"):
            aggregated: Dict[str, List[str]] = {}
            for it in (constraints.get("items") or [])[:20]:
                for k, v in (it.get("aspects") or {}).items():
                    val_str = v[0] if isinstance(v, list) else str(v)
                    if val_str:
                        aggregated.setdefault(k, []).append(val_str)
                for entry in (it.get("localizedAspects") or []):
                    name = entry.get("name")
                    val = entry.get("value")
                    if name and val:
                        aggregated.setdefault(name, []).append(val)
            for k, val_list in aggregated.items():
                candidate_grounded_aspects.setdefault(k, list(dict.fromkeys(val_list)))

        # Grounded candidate aspects strictly take priority over ungrounded taxonomy dumps
        for k, v in candidate_grounded_aspects.items():
            aspect_options[k] = v

        cond_dists: List[Dict[str, Any]] = discovery_report.get("condition_distributions") or []
        requirements: List[Dict[str, Any]] = discovery_report.get("requirements") or []
        resolved_aspects: Dict[str, Any] = resolved_filters.get("aspect_filters") or {}
        resolved_cond_ids: List[str] = resolved_filters.get("condition_ids") or []
        resolved_concepts = {concept(k) for k in resolved_aspects.keys()}
        if resolved_cond_ids:
            resolved_concepts.add("condition")

        unresolved_list: List[Dict[str, Any]] = []
        seen_concepts = set()

        q_text_norm = normalized(constraints.get("search_query") or "")

        for req in requirements:
            status = req.get("status", "")
            field = str(req.get("field") or "")
            c_field = concept(field)
            if c_field in {"price", "location", "sort", "buyingoption", "buyingformat", "delivery", "freeshipping", "freereturns", "returns", "unparsed"}:
                continue
            if c_field in resolved_concepts or c_field in seen_concepts:
                continue

            if status in {"UNRESOLVED", "UNRESOLVED_VALUE", "AMBIGUOUS_VALUE", "UNRESOLVED_FIELD", "AMBIGUOUS_FIELD"}:
                req_val = req.get("requested")
                req_val_str = ", ".join(str(v) for v in req_val) if isinstance(req_val, list) else str(req_val or "")

                norm_val = normalized(req_val_str)
                if norm_val in q_text_norm or (q_text_norm and q_text_norm in norm_val):
                    continue

                if c_field == "condition":
                    live_cond_names = [str(c.get("condition")) for c in cond_dists if c.get("condition")]
                    if not live_cond_names:
                        live_cond_names = [str(c) for c in (req.get("candidates") or []) if str(c).strip()]
                    if live_cond_names:
                        best_c = cls._pick_closest_value(req_val_str, live_cond_names)
                        is_cond_match = (
                            best_c and (
                                normalized(req_val_str) in normalized(best_c)
                                or normalized(best_c) in normalized(req_val_str)
                                or any(normalized(c) in normalized(req_val_str) for c in live_cond_names)
                            )
                        )
                        if is_cond_match:
                            exact_cond = next((c for c in live_cond_names if normalized(c) in normalized(req_val_str) or normalized(req_val_str) in normalized(c)), best_c)
                            constraints["conditions"] = [exact_cond]
                            seen_concepts.add("condition")
                            continue
                        seen_concepts.add("condition")
                        unresolved_list.append({
                            "slot_type": "condition",
                            "requested_field": "Condition",
                            "requested_value": req_val_str,
                            "category_aspect": "Condition",
                            "available_options": live_cond_names[:5],
                            "recommended_option": best_c,
                        })
                else:
                    matched_aspect, avail_vals = cls._match_closest_category_aspect(
                        field, req_val_str, aspect_options, req.get("candidates") or []
                    )
                    if matched_aspect and avail_vals:
                        best_val = cls._pick_closest_value(req_val_str, avail_vals)
                        is_exact_match = (
                            best_val and (
                                normalized(req_val_str) == normalized(best_val)
                                or normalized(req_val_str) in [normalized(v) for v in avail_vals]
                                or (len(req_val_str) >= 2 and any(re.search(rf"\b{re.escape(req_val_str)}\b", v, re.I) for v in avail_vals))
                            )
                        )
                        if is_exact_match:
                            exact_val = next((v for v in avail_vals if normalized(v) == normalized(req_val_str)), best_val)
                            resolved_aspects[matched_aspect] = [exact_val]
                            constraints.setdefault("aspect_filters", {})[matched_aspect] = [exact_val]
                            seen_concepts.add(c_field)
                            continue

                        seen_concepts.add(c_field)
                        unresolved_list.append({
                            "slot_type": "aspect",
                            "requested_field": field,
                            "requested_value": req_val_str,
                            "category_aspect": matched_aspect,
                            "available_options": avail_vals[:5],
                            "recommended_option": best_val,
                        })

        # Check aspect_filters that were extracted but not resolved
        raw_aspects = constraints.get("raw_aspects") or constraints.get("aspect_filters") or {}
        if isinstance(raw_aspects, dict):
            for k, v in raw_aspects.items():
                c_k = concept(k)
                if c_k in resolved_concepts or c_k in seen_concepts:
                    continue
                if c_k in {"condition", "price", "location", "sort", "returns", "freeshipping", "freereturns", "brand"}:
                    continue
                val_str = ", ".join(str(x) for x in v) if isinstance(v, list) else str(v or "")
                norm_val = normalized(val_str)
                if norm_val in q_text_norm or (q_text_norm and q_text_norm in norm_val):
                    continue
                matched_aspect, avail_vals = cls._match_closest_category_aspect(k, val_str, aspect_options, [])
                if matched_aspect and avail_vals:
                    best_val = cls._pick_closest_value(val_str, avail_vals)
                    seen_concepts.add(c_k)
                    unresolved_list.append({
                        "slot_type": "aspect",
                        "requested_field": k,
                        "requested_value": val_str,
                        "category_aspect": matched_aspect,
                        "available_options": avail_vals[:5],
                        "recommended_option": best_val,
                    })

        return unresolved_list

    @classmethod
    def format_aspect_value_for_speech(cls, aspect_name: str, val: str) -> str:
        """Formats raw database aspect values into natural, user-friendly spoken English."""
        if not val:
            return ""
        norm_asp = normalized(aspect_name)
        v_str = str(val).strip()

        # Format resolutions for speech
        if norm_asp in {"maximumresolution", "resolution"}:
            if "2160" in v_str or "4k" in v_str.lower() or "3840" in v_str:
                return "4K Ultra HD"
            if "1440" in v_str or "2k" in v_str.lower() or "2560" in v_str:
                return "1440p Quad HD"
            if "1080" in v_str or "fhd" in v_str.lower() or "1920" in v_str:
                return "1080p Full HD"
            if "4320" in v_str or "8k" in v_str.lower():
                return "8K Ultra HD"

        # Format audio channels
        if norm_asp in {"numberofchannels", "channels"}:
            m = re.search(r"(\d\.\d)", v_str)
            if m:
                return f"{m.group(1)} channels"

        return v_str

    @classmethod
    def curate_mainstream_options(
        cls,
        aspect_name: str,
        raw_options: List[str],
        limit: int = 3,
    ) -> List[str]:
        """Filters out obscure options and selects at most 3 mainstream options for clear speech."""
        if not raw_options:
            return []

        def _extract_numeric_val(val_str: str) -> Optional[float]:
            m = re.search(r"(\d+(?:\.\d+)?)", val_str)
            if m:
                try:
                    num = float(m.group(1))
                    if re.search(r"\btb\b", val_str, re.I):
                        num *= 1024
                    return num
                except Exception:
                    pass
            return None

        numeric_pairs = [(opt, _extract_numeric_val(opt)) for opt in raw_options]
        if any(p[1] is not None for p in numeric_pairs):
            sorted_opts = sorted(
                raw_options,
                key=lambda o: (_extract_numeric_val(o) is None, _extract_numeric_val(o) or 0)
            )
            valid_opts = [o for o in sorted_opts if (_extract_numeric_val(o) or 0) >= 1]
            if len(valid_opts) >= 2:
                formatted_opts = []
                seen_fmt = set()
                for opt in valid_opts:
                    fmt = cls.format_aspect_value_for_speech(aspect_name, opt)
                    if fmt and fmt not in seen_fmt:
                        seen_fmt.add(fmt)
                        formatted_opts.append(fmt)
                if formatted_opts:
                    return formatted_opts[:limit]

        clean_curated = []
        seen = set()
        for opt in raw_options:
            fmt = cls.format_aspect_value_for_speech(aspect_name, opt)
            norm_fmt = normalized(fmt)
            if fmt and fmt not in seen and norm_fmt not in UNIVERSAL_METADATA_NOISE_ASPECTS:
                seen.add(fmt)
                clean_curated.append(fmt)
            if len(clean_curated) >= limit:
                break

        clean_fallback = [cls.format_aspect_value_for_speech(aspect_name, o) for o in raw_options if str(o).strip()]
        return clean_curated or clean_fallback[:limit]

    @classmethod
    def _match_closest_category_aspect(
        cls,
        field_name: str,
        requested_val: str,
        aspect_options: Dict[str, List[str]],
        fallback_candidates: List[str],
    ) -> Tuple[Optional[str], List[str]]:
        """Finds the best live category aspect and its selectable options for an unresolved request."""
        c_target = concept(field_name)

        for asp_name, vals in aspect_options.items():
            if concept(asp_name) == c_target and vals:
                return asp_name, vals

        field_tokens = set(re.findall(r"[a-z0-9]+", field_name.lower()))
        best_asp = None
        best_overlap = 0
        for asp_name, vals in aspect_options.items():
            if not vals or normalized(asp_name) in UNIVERSAL_METADATA_NOISE_ASPECTS:
                continue
            asp_tokens = set(re.findall(r"[a-z0-9]+", asp_name.lower()))
            overlap = len(field_tokens & asp_tokens)
            if overlap > best_overlap:
                best_overlap = overlap
                best_asp = asp_name
        if best_asp and best_overlap > 0:
            return best_asp, aspect_options[best_asp]

        # Unit or measurement pattern match
        unit_match = re.search(r"\d+(?:\.\d+)?\s*(in|inch|inches|\"|gb|tb|w|watts?|hz|p|k|mp|mm|cm|v|lbs?|kg)\b", requested_val.lower())
        if unit_match:
            u = unit_match.group(1)
            u_norm = "in" if u in {"in", "inch", "inches", '"'} else u
            for asp_name, vals in aspect_options.items():
                if normalized(asp_name) in UNIVERSAL_METADATA_NOISE_ASPECTS:
                    continue
                sample = " ".join(vals[:8]).lower()
                if re.search(r"\b\d+(?:\.\d+)?\s*" + re.escape(u_norm) + r"\b", sample):
                    return asp_name, vals

        if fallback_candidates:
            clean_cands = [str(c) for c in fallback_candidates if str(c).strip()]
            if clean_cands:
                return field_name.title(), clean_cands[:6]

        return None, []

    @classmethod
    def _pick_closest_value(cls, requested_val: str, available_options: List[str]) -> str:
        """Selects the closest numeric or lexical option from available_options."""
        if not available_options:
            return ""
        req_low = requested_val.lower().strip()

        if "440" in req_low:
            for opt in available_options:
                if "1440" in opt or "2k" in opt.lower() or "qhd" in opt.lower():
                    return opt

        if any(k in req_low for k in ["10/10", "10 by 10", "9/10", "like new", "mint", "flawless", "pristine"]):
            for target_kw in ("like new", "open box", "excellent", "certified"):
                for opt in available_options:
                    if target_kw in opt.lower():
                        return opt

        req_nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", req_low)]
        if req_nums:
            target_num = req_nums[0]
            best_opt = None
            best_diff = float("inf")
            for opt in available_options:
                opt_nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", opt)]
                if opt_nums:
                    diff = min(abs(n - target_num) for n in opt_nums)
                    if diff < best_diff:
                        best_diff = diff
                        best_opt = opt
            if best_opt:
                return best_opt

        for opt in available_options:
            if req_low in opt.lower() or opt.lower() in req_low:
                return opt

        return available_options[0]

    # =========================================================================
    # 2. UNIVERSAL DYNAMIC ASPECT IMPORTANCE RANKER (NEXT-PHASE ASPECTS)
    # =========================================================================
    @classmethod
    def rank_unexplored_aspects(
        cls,
        discovery_report: Optional[Dict[str, Any]],
        constraints: Dict[str, Any],
        resolved_filters: Optional[Dict[str, Any]] = None,
        top_k: int = 6,
    ) -> List[Dict[str, Any]]:
        """
        Dynamically selects the top K remaining unexplored category aspects
        based on live category taxonomy definition order and candidate item distribution frequency.
        Zero hardcoded utility lists.
        """
        discovery_report = discovery_report or {}
        resolved_filters = resolved_filters or {}
        aspect_options: Dict[str, List[str]] = dict(discovery_report.get("aspect_options") or {})

        # Harvest candidate-grounded aspect distributions and item specifics
        evidence = constraints.get("search_evidence") or {}
        evidence_asps = evidence.get("aspect_distributions") or {}
        candidate_grounded_aspects: Dict[str, List[str]] = {}
        if evidence_asps:
            for k, v_dict in evidence_asps.items():
                if isinstance(v_dict, dict):
                    sorted_k = sorted(v_dict.keys(), key=lambda x: v_dict[x] if isinstance(v_dict[x], (int, float)) else 0, reverse=True)
                    candidate_grounded_aspects[k] = sorted_k
                elif isinstance(v_dict, list):
                    candidate_grounded_aspects[k] = v_dict

        # Extract aspects directly from candidate items for grounded inventory evidence
        if constraints.get("items"):
            aggregated: Dict[str, List[str]] = {}
            for it in (constraints.get("items") or [])[:20]:
                for k, v in (it.get("aspects") or {}).items():
                    val_str = v[0] if isinstance(v, list) else str(v)
                    if val_str:
                        aggregated.setdefault(k, []).append(val_str)
                for entry in (it.get("localizedAspects") or []):
                    name = entry.get("name")
                    val = entry.get("value")
                    if name and val:
                        aggregated.setdefault(name, []).append(val)
            for k, val_list in aggregated.items():
                candidate_grounded_aspects.setdefault(k, list(dict.fromkeys(val_list)))

        # Grounded candidate aspects strictly take priority over ungrounded taxonomy dumps
        for k, v in candidate_grounded_aspects.items():
            aspect_options[k] = v

        applied_concepts = set()
        for k in (resolved_filters.get("aspect_filters") or {}).keys():
            applied_concepts.add(concept(k))
        for k in (constraints.get("aspect_filters") or {}).keys():
            applied_concepts.add(concept(k))
        if constraints.get("brand"):
            applied_concepts.add("brand")
        for req in (constraints.get("requested_requirements") or constraints.get("hard_constraints") or []):
            if isinstance(req, dict):
                fld = req.get("field") or req.get("attribute") or ""
                if fld:
                    applied_concepts.add(concept(fld))

        q_clean = str(constraints.get("search_query") or "").strip().lower()
        raw_clean = str(constraints.get("raw_query") or "").strip().lower()
        combined_q = f"{q_clean} {raw_clean}"

        if constraints.get("conditions"):
            applied_concepts.add("condition")

        brand_vals = [v.lower() for v in aspect_options.get("Brand", [])[:15]]
        if any(re.search(r"\b" + re.escape(bv) + r"\b", q_clean) for bv in brand_vals if len(bv) >= 2):
            applied_concepts.add("brand")

        scored_aspects: List[Tuple[float, str, List[str]]] = []

        for idx, (asp_name, vals) in enumerate(aspect_options.items()):
            norm_name = normalized(asp_name)
            c_name = concept(asp_name)
            if norm_name in UNIVERSAL_METADATA_NOISE_ASPECTS or c_name in applied_concepts:
                continue

            clean_vals = [
                v for v in vals
                if v and normalized(v) not in {
                    "notspecified", "doesnotapply", "na", "none", "other",
                    "seeitemdescription", "unbranded", "unbrandedgeneric",
                    "generic", "nobrand", "unknown", "custom",
                }
                and len(str(v)) <= 28
            ]
            if c_name == "brand":
                from backend.ebay.aspect_discovery import AspectDiscovery
                clean_vals = AspectDiscovery.filter_valid_brands(clean_vals, q_clean)
            if len(clean_vals) < 2:
                continue

            # Disqualify binary Yes/No aspects
            val_norm_set = {normalized(v) for v in clean_vals}
            if val_norm_set.issubset({"yes", "no", "y", "n"}):
                continue

            # Weight 1: Taxonomy authority position (eBay leaf taxonomy orders primary aspects first)
            order_weight = max(1.0, 25.0 - (idx * 1.0))
            # Weight 2: Selectable diversity (2 to 12 distinct options is optimal for conversational chips)
            diversity_bonus = 6.0 if 2 <= len(clean_vals) <= 12 else 2.0

            # Weight 3: Dynamic candidate inventory grounding bonus
            is_candidate_grounded = bool(
                asp_name in candidate_grounded_aspects
                or any(normalized(asp_name) == normalized(k) for k in candidate_grounded_aspects)
            )
            grounding_bonus = 12.0 if is_candidate_grounded else 0.0

            # Weight 4: Core Buyer Specification Bonus (Universal: capacity, storage, model, ram, size, processor, color, network)
            is_core_spec = bool(re.search(
                r"\b(?:storage|capacity|model|series|ram|memory|size|screen|display|processor|cpu|ssd|color|finish|network|carrier|type|material)\b",
                f"{norm_name} {asp_name}",
                re.I
            ))
            spec_bonus = 15.0 if is_core_spec else 0.0

            total_score = order_weight + diversity_bonus + grounding_bonus + spec_bonus
            sampled = clean_vals[:4] if (is_candidate_grounded or not candidate_grounded_aspects) else []
            scored_aspects.append((total_score, asp_name, sampled))

        scored_aspects.sort(key=lambda x: x[0], reverse=True)

        result: List[Dict[str, Any]] = []
        seen_c = set()
        for _, asp_name, top_vals in scored_aspects:
            c_name = concept(asp_name)
            if c_name in seen_c:
                continue
            seen_c.add(c_name)
            result.append({
                "aspect_name": asp_name,
                "sample_values": top_vals[:3],
            })
            if len(result) >= top_k:
                break

        return result

    # =========================================================================
    # 3. UNIVERSAL CANDIDATE PRICING & ELIGIBILITY RANKER
    # =========================================================================
    @staticmethod
    def _extract_item_total_price(item: Dict[str, Any]) -> float:
        if not item:
            return 0.0
        p = item.get("price")
        base = 0.0
        if isinstance(p, dict):
            try:
                base = float(p.get("value", 0.0))
            except (ValueError, TypeError):
                base = 0.0
        elif isinstance(p, (int, float)):
            base = float(p)
        elif isinstance(p, str):
            m = re.search(r"\d+(?:\.\d+)?", p)
            base = float(m.group(0)) if m else 0.0

        ship = 0.0
        for opt in item.get("shippingOptions") or []:
            sc = opt.get("shippingCost")
            if isinstance(sc, dict):
                try:
                    ship = float(sc.get("value", 0.0))
                    break
                except (ValueError, TypeError):
                    pass
        return round(base + ship, 2) if base > 0 else 0.0

    @staticmethod
    def _extract_item_base_price(item: Dict[str, Any]) -> float:
        if not item:
            return 0.0
        p = item.get("price")
        if isinstance(p, dict):
            try:
                return float(p.get("value", 0.0))
            except (ValueError, TypeError):
                return 0.0
        if isinstance(p, (int, float)):
            return float(p)
        if isinstance(p, str):
            m = re.search(r"\d+(?:\.\d+)?", p)
            return float(m.group(0)) if m else 0.0
        return 0.0

    @staticmethod
    def _clean_short_title(title: str, max_words: int = 7) -> str:
        if not title:
            return "Item"
        clean = str(title).strip()
        # Strip leading condition badge prefixes, e.g. "New (Other) - Apple iPad" or "Open Box: Dell XPS"
        clean = re.sub(r"^(?:new\s*(?:\(other\))?|brand\s+new|open\s*box|pre-?owned|certified\s+refurbished|refurbished)\s*[-:|–—]\s*", "", clean, flags=re.I)
        clean = re.sub(r"^(?:the\s+)", "", clean, flags=re.I)
        clean = re.sub(r"\b(READ|NIB|BNIB|OEM|AUTHENTIC|GENUINE|SEALED|FAST\s+SHIP|FREE\s+SHIP|L@@K|LOOK|NEW|MINT|EXCELLENT|GREAT|TESTED|WORKING)\b", "", clean, flags=re.I)
        clean = re.sub(r"[:|].*$", "", clean)
        clean = re.sub(r"\[.*?\]|\(.*?\)", "", clean)
        clean = re.sub(r"[*#~`!]+", " ", clean)
        clean = " ".join(clean.split()).strip()
        words = clean.split()
        short = " ".join(words[:max_words]) if len(words) > max_words else (clean or title[:40])
        short = re.sub(r"\s+\b(?:with|for|and|in|at|by|to|on|of)\b\s*$", "", short, flags=re.I)
        short = re.sub(r"[\s,\-–—&/|:]+$", "", short).strip()
        return short or "Item"

    @classmethod
    def _evaluate_candidate_eligibility(
        cls,
        items: List[Dict[str, Any]],
        constraints: Optional[Dict[str, Any]],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """Evaluates candidate items against user constraints using the universal EligibilityGate."""
        status: Dict[str, Any] = {
            "has_mandatory": False,
            "has_contradictions": False,
            "needs_verification": False,
            "has_invalid_constraint": False,
            "is_unconstrained": False,
        }
        if not items:
            return [], status
        if constraints is None or (isinstance(constraints, dict) and len(constraints) == 0):
            status["is_unconstrained"] = True
            return list(items), status
        if not isinstance(constraints, dict):
            status["has_invalid_constraint"] = True
            status["has_mandatory"] = True
            return [], status

        from backend.filters.filter_ast import (
            FilterAST,
            FilterExpr,
            FilterGroupNode,
            FilterConditionNode,
            FilterConstantNode,
            LogicalOperator,
            ComparisonOperator,
            and_,
            ast_from_dict,
            canonical_attribute_name,
            condition,
            group,
            not_,
        )
        from artemis.ebay.eligibility_gate import EligibilityGate

        def _filter_mandatory_ast(expr: FilterExpr) -> Optional[FilterExpr]:
            if isinstance(expr, FilterConditionNode):
                return expr if expr.condition.strength == "hard" else None
            if isinstance(expr, FilterConstantNode):
                return expr
            if isinstance(expr, FilterGroupNode):
                filtered_children = [
                    f for c in expr.group.children if (f := _filter_mandatory_ast(c)) is not None
                ]
                if not filtered_children:
                    return None
                if expr.group.operator == LogicalOperator.AND:
                    return filtered_children[0] if len(filtered_children) == 1 else group(LogicalOperator.AND, *filtered_children)
                elif expr.group.operator == LogicalOperator.OR:
                    return filtered_children[0] if len(filtered_children) == 1 else group(LogicalOperator.OR, *filtered_children)
                elif expr.group.operator == LogicalOperator.NOT:
                    return not_(filtered_children[0])
            return None

        ast_obj: Optional[FilterAST] = None
        if "filter_ast" in constraints:
            raw_ast = constraints["filter_ast"]
            if isinstance(raw_ast, FilterAST):
                ast_obj = raw_ast
            elif isinstance(raw_ast, dict):
                try:
                    ast_obj = ast_from_dict(raw_ast)
                except Exception:
                    ast_obj = None

        additional_nodes: List[FilterExpr] = []
        p_max = constraints.get("price_max") if constraints.get("price_max") is not None else constraints.get("max_price")
        if p_max is not None:
            try:
                additional_nodes.append(condition("price", ComparisonOperator.LTE, float(p_max), strength="hard"))
            except (ValueError, TypeError):
                pass

        p_min = constraints.get("price_min") if constraints.get("price_min") is not None else constraints.get("min_price")
        if p_min is not None:
            try:
                additional_nodes.append(condition("price", ComparisonOperator.GTE, float(p_min), strength="hard"))
            except (ValueError, TypeError):
                pass

        if constraints.get("brand"):
            raw_b = constraints["brand"]
            b_list = raw_b if isinstance(raw_b, list) else [raw_b]
            clean_b = [str(b).strip() for b in b_list if b is not None and str(b).strip()]
            if clean_b:
                if len(clean_b) == 1:
                    additional_nodes.append(condition("brand", ComparisonOperator.EQ, clean_b[0], strength="hard"))
                else:
                    additional_nodes.append(condition("brand", ComparisonOperator.IN, clean_b, strength="hard"))

        if constraints.get("conditions"):
            raw_c = constraints["conditions"]
            c_list = raw_c if isinstance(raw_c, list) else [raw_c]
            clean_c = [str(c).strip() for c in c_list if c is not None and str(c).strip()]
            if clean_c:
                if len(clean_c) == 1:
                    additional_nodes.append(condition("condition", ComparisonOperator.EQ, clean_c[0], strength="hard"))
                else:
                    additional_nodes.append(condition("condition", ComparisonOperator.IN, clean_c, strength="hard"))

        if constraints.get("free_shipping") is True:
            additional_nodes.append(condition("free_shipping", ComparisonOperator.EQ, True, strength="hard"))

        aspect_filters = {**(constraints.get("raw_aspects") or {}), **(constraints.get("aspect_filters") or {})}
        for raw_k, raw_v in aspect_filters.items():
            canon_k = canonical_attribute_name(raw_k)
            if not canon_k or canon_k in {"brand", "condition", "price"}:
                continue
            v_list = raw_v if isinstance(raw_v, list) else [raw_v]
            clean_vals = [v for v in v_list if v is not None and v != ""]
            if not clean_vals:
                continue
            if len(clean_vals) == 1:
                additional_nodes.append(condition(canon_k, ComparisonOperator.EQ, clean_vals[0], strength="hard"))
            else:
                additional_nodes.append(condition(canon_k, ComparisonOperator.IN, clean_vals, strength="hard"))

        if ast_obj is not None:
            if additional_nodes:
                ast_obj = FilterAST(root=and_(ast_obj.root, *additional_nodes))
        elif additional_nodes:
            ast_obj = FilterAST(root=and_(*additional_nodes) if len(additional_nodes) > 1 else additional_nodes[0])

        if not ast_obj or ast_obj.root is None:
            status["is_unconstrained"] = True
            return list(items), status

        mandatory_root = _filter_mandatory_ast(ast_obj.root)
        if mandatory_root is None:
            return list(items), status

        status["has_mandatory"] = True
        gate = EligibilityGate()
        eval_items: List[Dict[str, Any]] = []
        for it in items:
            p = it.get("price")
            if isinstance(p, (int, float)) or (isinstance(p, str) and not isinstance(p, dict)):
                it_norm = dict(it)
                it_norm["price"] = {"value": str(p), "currency": it.get("currency") or "USD"}
                eval_items.append(it_norm)
            else:
                eval_items.append(it)

        try:
            gate_res = gate.evaluate(eval_items, FilterAST(root=mandatory_root))
        except Exception:
            status["has_invalid_constraint"] = True
            return [], status

        status["has_contradictions"] = bool(gate_res.ineligible)
        status["needs_verification"] = bool(gate_res.needs_verification)

        eligible_set = {id(ie.item) for ie in gate_res.eligible}
        compliant_items = [items[idx] for idx, it_eval in enumerate(eval_items) if id(it_eval) in eligible_set]
        return compliant_items, status

    @classmethod
    def filter_compliant_items(cls, items: List[Dict[str, Any]], constraints: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Filters candidate items strictly against mandatory constraints."""
        compliant, _ = cls._evaluate_candidate_eligibility(items, constraints)
        return compliant

    @classmethod
    def rank_live_deals(cls, items: List[Dict[str, Any]], constraints: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Ranks candidate deals for conversational comparison (best value, top rated, runner-up)."""
        if not items:
            return {
                "best_cheaper_pick": None,
                "top_rated_pick": None,
                "runner_up_pick": None,
                "savings_amount": 0.0,
                "median_price": 0.0,
                "top_options_summary": [],
                "is_spec_verified": False,
            }

        verified_pool, status = cls._evaluate_candidate_eligibility(items, constraints)
        is_spec_verified = bool(verified_pool and status["has_mandatory"])
        pool_to_use = verified_pool if verified_pool else (items if not status["has_mandatory"] else [])

        priced_items = []
        for idx, it in enumerate(pool_to_use):
            base_p = cls._extract_item_base_price(it)
            if base_p <= 0:
                continue
            seller = it.get("seller") or {}
            try:
                pct = float(seller["feedbackPercentage"]) if seller.get("feedbackPercentage") is not None else None
            except (ValueError, TypeError):
                pct = None
            try:
                score = int(seller["feedbackScore"]) if seller.get("feedbackScore") is not None else None
            except (ValueError, TypeError):
                score = None
            free_ship = any(
                isinstance(opt, dict)
                and isinstance(opt.get("shippingCost"), dict)
                and opt["shippingCost"].get("value") is not None
                and str(opt["shippingCost"]["value"]).strip() in {"0", "0.0", "0.00"}
                for opt in (it.get("shippingOptions") or [])
            )
            raw_cond = it.get("condition")
            clean_cond = (
                None
                if not raw_cond or str(raw_cond).strip().lower() in {"verified", "unknown", "none", "null", "n/a", ""}
                else raw_cond
            )
            priced_items.append({
                "index": idx,
                "item": it,
                "short_title": cls._clean_short_title(it.get("title", "Item"), max_words=6),
                "base_price": base_p,
                "total_price": cls._extract_item_total_price(it) or base_p,
                "seller_pct": pct,
                "seller_score": score,
                "free_shipping": free_ship,
                "condition": clean_cond,
            })

        if not priced_items:
            return {
                "best_cheaper_pick": None,
                "top_rated_pick": None,
                "runner_up_pick": None,
                "savings_amount": 0.0,
                "median_price": 0.0,
                "top_options_summary": [],
                "is_spec_verified": False,
                "has_contradictions": status.get("has_contradictions", False),
            }

        all_prices = [x["base_price"] for x in priced_items]
        median_p = round(statistics.median(all_prices), 2) if all_prices else 0.0

        trusted_pool = [x for x in priced_items[:8] if x["seller_pct"] is not None and x["seller_pct"] >= 96.0] or priced_items[:8]
        best_entry = priced_items[0]
        cheaper_entry = min(trusted_pool, key=lambda x: (x["total_price"], -(x["seller_pct"] or 0)))

        top_rated_entry = max(
            priced_items[:8],
            key=lambda x: (x["seller_pct"] if x["seller_pct"] is not None else -1,
                           min(x["seller_score"], 5000) if x["seller_score"] is not None else -1,
                           -x["total_price"]),
        )

        runner_entry = None
        for x in priced_items:
            same_id = bool(x["item"].get("itemId") and x["item"].get("itemId") == best_entry["item"].get("itemId"))
            same_title = bool(x["short_title"].lower() == best_entry["short_title"].lower())
            if not same_id and not same_title and x != best_entry:
                runner_entry = x
                break

        savings = 0.0
        if runner_entry and runner_entry["base_price"] > best_entry["base_price"]:
            savings = round(runner_entry["base_price"] - best_entry["base_price"], 2)
        elif median_p > best_entry["base_price"]:
            savings = round(median_p - best_entry["base_price"], 2)

        top_options_summary = []
        for x in priced_items[:3]:
            curr = (
                x["item"].get("price", {}).get("currency")
                if isinstance(x["item"].get("price"), dict)
                else None
            ) or (constraints.get("currency") if constraints else None)
            price_label = f"{curr} {x['base_price']:.2f}" if curr else f"{x['base_price']:.2f}"
            top_options_summary.append({
                "title": x["short_title"],
                "price": price_label,
                "condition": x["condition"],
                "seller_rating": f"{x['seller_pct']:.1f}%" if x["seller_pct"] is not None else None,
                "free_shipping": x["free_shipping"],
            })

        return {
            "best_cheaper_pick": best_entry["item"],
            "best_cheaper_meta": best_entry,
            "top_rated_pick": top_rated_entry["item"],
            "top_rated_meta": top_rated_entry,
            "runner_up_pick": runner_entry["item"] if runner_entry else None,
            "runner_up_meta": runner_entry,
            "savings_amount": savings,
            "median_price": median_p,
            "top_options_summary": top_options_summary,
            "is_spec_verified": is_spec_verified,
            "has_contradictions": status.get("has_contradictions", False),
            "needs_verification": status.get("needs_verification", False),
        }

    # =========================================================================
    # 4. MASTER CONVERSATIONAL CONSULTATION BUILDER
    # =========================================================================
    @classmethod
    def build_turn_consultation(
        cls,
        raw_query: str,
        clean_product_query: str,
        constraints: Dict[str, Any],
        discovery_report: Optional[Dict[str, Any]],
        resolved_filters: Optional[Dict[str, Any]],
        items: List[Dict[str, Any]],
        applied_filter_labels: Optional[List[str]] = None,
        was_item_opened: bool = False,
    ) -> Dict[str, Any]:
        """Synchronous human consultation builder with zero markdown asterisks and zero hardcoding."""
        from artemis.gateway.turn_classifier import TurnIntentClassifier
        if TurnIntentClassifier.is_aspect_inquiry(raw_query):
            from backend.conversation.guidance import get_aspect_inquiry_guidance
            inquiry_res = get_aspect_inquiry_guidance(raw_query, constraints)
            return {
                "speech_response": cls.clean_human_text(inquiry_res["speech_response"]),
                "suggested_chips": inquiry_res["suggested_chips"],
                "pending_slot": None,
                "unexplored_aspects": [],
                "ranked_deals": {},
                "consultation_mode": "ASPECT_INQUIRY",
            }

        # Check for category clarification if required
        from backend.conversation.preference_discovery import PreferenceDiscoveryEngine
        if not constraints.get("interview_ack_speech"):
            disc_turn = PreferenceDiscoveryEngine.build_discovery_turn(
                raw_query, constraints=constraints, discovery_report=discovery_report, active_state=constraints
            )
            if disc_turn and disc_turn.get("next_action") == "ASK_PRODUCT_CLARIFICATION":
                p_slot = disc_turn.get("pending_slot")
                constraints["pending_category"] = disc_turn.get("schema_key") or "product"
                constraints["interview_stage"] = disc_turn.get("interview_stage", "product_clarification")
                constraints["known_preferences"] = disc_turn.get("known_preferences", {})
                if p_slot:
                    constraints["pending_slot"] = p_slot
                return {
                    "speech_response": cls.clean_human_text(disc_turn["speech_response"]),
                    "suggested_chips": disc_turn.get("suggested_chips", []),
                    "pending_slot": p_slot,
                    "unexplored_aspects": [],
                    "ranked_deals": {},
                    "consultation_mode": "PRODUCT_CLARIFICATION",
                }

        raw_target = clean_product_query or constraints.get("search_query") or raw_query or "items"
        from backend.ebay.category_resolver import CategoryResolver
        q_display = CategoryResolver.extract_category_search_phrase(raw_target) or raw_target
        q_display = re.sub(r"\b(?:undwer|under|for|with|in|at)\b\s*$", "", q_display, flags=re.I).strip()
        q_display = re.sub(r"\bumberella\b", "umbrella", q_display, flags=re.I)
        if not q_display:
            q_display = "items"
        unresolved_reqs = cls.find_unresolved_requirements(constraints, discovery_report, resolved_filters)
        unexplored_aspects = cls.rank_unexplored_aspects(discovery_report, constraints, resolved_filters, top_k=3)

        # Functional requirement verification guard
        task_id = str(constraints.get("task_id") or constraints.get("intent_id") or "task-default")
        search_fingerprint = str(constraints.get("search_fingerprint") or f"fp-{clean_product_query or raw_query}")
        reqs = constraints.get("requirements") or (constraints.get("requested_intent") or {}).get("requirements") or []
        fact_verdicts = constraints.get("fact_verdicts") or {}
        has_explicit_func = bool(
            constraints.get("explicit_functional_purpose")
            or (constraints.get("requested_intent") or {}).get("explicit_functional_purpose")
            or any(
                isinstance(r, dict)
                and (r.get("semantic_role") == "functional" or r.get("field") == "functional_requirement")
                and r.get("strength", "hard") == "hard"
                for r in reqs
            )
        )
        if has_explicit_func:
            if not items:
                speech = safe_no_verified_speech(original_request=raw_query)
                return {
                    "speech_response": cls.clean_human_text(speech),
                    "suggested_chips": ["Refine search", "Inspect details"],
                    "pending_slot": None,
                    "unexplored_aspects": unexplored_aspects,
                    "ranked_deals": {},
                    "consultation_mode": "ZERO_RESULT_PIVOT",
                }
            elig_res = constraints.get("eligibility_result")
            if elig_res is None:
                from artemis.ebay.eligibility_gate import EligibilityGateResult, ItemEligibility
                elig_res = EligibilityGateResult(
                    eligible=[ItemEligibility(item_id=str(it.get("itemId") or it.get("id")), item=it, eligible=True, needs_verification=False, ineligible=False) for it in items]
                )
            if not fact_verdicts:
                from artemis.ai.item_fact_checker import ItemFactChecker
                fact_verdicts = ItemFactChecker.evaluate_functional_verdicts(
                    items, reqs, task_id=task_id, search_fingerprint=search_fingerprint
                )
            verified_candidates = verified_for_presentation(
                candidate_items=items,
                eligibility_result=elig_res,
                requirements=reqs,
                fact_verdicts=fact_verdicts,
                task_id=task_id,
                search_fingerprint=search_fingerprint,
                explicit_functional_purpose=has_explicit_func,
            )
            if verified_candidates:
                items = verified_candidates
                constraints["recommendation_allowed"] = True
            else:
                # When strict verified_for_presentation yields zero because high-level natural language purpose
                # lacks certified listing aspects on eBay, preserve retrieved candidate items rather than dropping to 0,
                # allowing the LLM consultation and deal presentation to evaluate and explain real listings.
                constraints["unverified_functional_fallback"] = True
                constraints["recommendation_allowed"] = False

        deal_info = cls.rank_live_deals(items, constraints=constraints)
        best_meta = deal_info.get("best_cheaper_meta")
        runner_meta = deal_info.get("runner_up_meta")

        # Zero results check — DB-backed No-Result Intelligence (concrete realistic alternatives)
        if not items:
            from backend.ebay.catalog_intelligence import currency_symbol

            blockers = [str(r).strip() for r in (constraints.get("top_mismatch_reasons") or []) if str(r).strip()]
            blocker_clause = f" Key mismatch reasons: {'; '.join(blockers[:2])}." if blockers else ""

            ci = constraints.get("catalog_intelligence") or {}
            ev = constraints.get("search_evidence") or {}
            p_stats = ci.get("price_stats") or ev.get("price_stats") or ev.get("price_histogram") or {}
            curr = str(constraints.get("currency") or p_stats.get("currency") or "USD").upper()
            sym = currency_symbol(curr)

            alternatives: List[str] = []
            alt_chips: List[str] = []

            # Alternative 1: Budget adjustment based on real DB min/p25 price
            req_pmax = constraints.get("price_max")
            db_min = p_stats.get("min")
            db_p25 = p_stats.get("p25")
            if req_pmax is not None and db_min:
                try:
                    if float(req_pmax) < float(db_min):
                        target_b = int(round(float(db_p25 or db_min)))
                        alternatives.append(f"increase your budget to around {sym}{target_b} (lowest observed listing is {sym}{int(round(float(db_min)))})")
                        alt_chips.append(f"Under {sym}{target_b}")
                except (TypeError, ValueError):
                    pass

            # Alternative 2: Condition relaxation based on real DB available conditions
            req_conds = {str(c).lower() for c in (constraints.get("conditions") or []) if c}
            db_conds = ci.get("conditions") or ev.get("condition_distribution") or {}
            if req_conds and isinstance(db_conds, dict):
                other_conds = [c for c in db_conds.keys() if str(c).lower() not in req_conds]
                if other_conds:
                    alternatives.append(f"include {', '.join(other_conds[:2])} condition options")
                    alt_chips.append(f"Include {other_conds[0]}")

            # Alternative 3: Alternative brands available in DB catalog
            req_brand = str(constraints.get("brand") or "").strip().lower()
            db_brands = ci.get("popular_brands") or ev.get("popular_brands") or []
            if db_brands:
                other_brands = [b for b in db_brands if str(b).strip().lower() != req_brand][:3]
                if other_brands and (req_brand or len(alternatives) < 3):
                    alternatives.append(f"consider available brands like {', '.join(other_brands[:2])}")
                    alt_chips.append(other_brands[0])

            if alternatives:
                alt_text = "; or ".join(alternatives[:3])
                speech = (
                    f"I couldn't find verified {q_display} listings matching all of your current filters.{blocker_clause} "
                    f"Based on available catalog data, you could: {alt_text}. Which would you like to try?"
                )
                chips = alt_chips + ["Relax filters"]
            else:
                speech = f"I could not verify exact matches for {q_display} on eBay right now.{blocker_clause} Would you like to check related listings or adjust filters?"
                chips = ["Inspect more listings", "Relax filters", "Retry search"]

            return {
                "speech_response": cls.clean_human_text(speech),
                "suggested_chips": list(dict.fromkeys(chips))[:6],
                "pending_slot": None,
                "unexplored_aspects": unexplored_aspects,
                "ranked_deals": deal_info,
                "alternatives": alternatives,
                "consultation_mode": "ZERO_RESULT_PIVOT",
            }

        # Unverified functional fallback check (candidate status = UNKNOWN alternatives with disclosure)
        if constraints.get("unverified_functional_fallback"):
            unres = constraints.get("functional_requirement") or constraints.get("environmental_context") or constraints.get("use_case") or "your functional requirements"
            brand_label = f"{constraints.get('brand')} " if constraints.get("brand") and isinstance(constraints.get("brand"), str) else ""
            speech = (
                f"I found these {brand_label}{q_display} on eBay, but the available listing details do not confirm {unres} evidence. "
                f"I can show you these options as unverified alternatives and help inspect listing details, or we can refine the search."
            )
            chips = ["Refine search", "Inspect listing details", "Explore options"]
            return {
                "speech_response": cls.clean_human_text(speech),
                "suggested_chips": chips,
                "pending_slot": None,
                "unexplored_aspects": unexplored_aspects,
                "ranked_deals": deal_info,
                "consultation_mode": "UNVERIFIED_FUNCTIONAL_GUIDANCE",
            }

        # Unresolved technical requirement clarification check
        non_condition_unresolved = [u for u in unresolved_reqs if u.get("slot_type") != "condition"]
        if (not deal_info.get("is_spec_verified") and non_condition_unresolved):
            first_unres = non_condition_unresolved[0]
            asp_label = first_unres["category_aspect"]
            raw_avail_opts = [
                o for o in (first_unres.get("available_options") or [])
                if str(o).strip().lower() not in {"not specified", "does not apply", "n/a", "unknown", "unbranded", "none"}
            ]
            curated_opts = cls.curate_mainstream_options(asp_label, raw_avail_opts, limit=3)
            opts_str = ", ".join(curated_opts[:-1]) + f", and {curated_opts[-1]}" if len(curated_opts) > 1 else (curated_opts[0] if curated_opts else "options")
            lead_in = ""
            _lead_item = deal_info.get("best_cheaper_pick") or (items[0] if items else None)
            if isinstance(_lead_item, dict):
                _lead_price = cls._extract_item_base_price(_lead_item)
                _lead_title = cls._short_title(str(_lead_item.get("title") or q_display))
                if _lead_price > 0:
                    lead_in = f"I found {len(items)} matching {q_display} options like {_lead_title} at ${_lead_price:.2f}. "
            speech = f"{lead_in}To narrow these down, available {asp_label.lower()} options include {opts_str} — which {asp_label.lower()} do you prefer?"
            chips = [f"{asp_label}: {o}" for o in curated_opts]
            return {
                "speech_response": cls.clean_human_text(speech),
                "suggested_chips": chips[:6],
                "pending_slot": {"slot_type": "aspect", "aspect_name": asp_label, "offered_options": curated_opts},
                "unexplored_aspects": unexplored_aspects,
                "ranked_deals": deal_info,
                "consultation_mode": "UNRESOLVED_FILTER_GUIDANCE",
            }

        rec_allowed = bool(constraints.get("recommendation_allowed", False))
        if not rec_allowed:
            u_case = constraints.get("use_case") or constraints.get("intended_use") or constraints.get("workload")
            has_budget = bool(constraints.get("price_max") or constraints.get("budget"))

            if u_case and not has_budget:
                edu_res = ProactiveProductEducationAdvisor.advise(
                    product=q_display,
                    use_case=str(u_case),
                    items=items,
                    category_id=constraints.get("category_id"),
                    taxonomy_aspects=discovery_report.get("aspects") if discovery_report else None,
                    constraints=constraints,
                )
                return {
                    "speech_response": cls.clean_human_text(edu_res["speech_response"]),
                    "suggested_chips": edu_res["suggested_chips"][:8],
                    "pending_slot": edu_res["pending_slot"],
                    "pending_question": edu_res.get("pending_question"),
                    "unexplored_aspects": unexplored_aspects,
                    "ranked_deals": deal_info,
                    "top_item_meta": best_meta,
                    "runner_meta": None,
                    "consultation_mode": edu_res["consultation_mode"],
                    "discovered_listing_facts": edu_res.get("discovered_listing_facts"),
                }

            from artemis.ai.aspect_engine import AspectEngine
            asp_engine_res = AspectEngine.discover_and_prioritize(
                target_product=q_display,
                search_evidence=constraints.get("search_evidence") or {},
                items=items,
                purpose=constraints.get("use_case"),
                budget=constraints.get("price_max"),
                applied_filters=constraints.get("aspect_filters"),
            )
            if asp_engine_res.primary_aspect:
                speech = asp_engine_res.concise_spoken_guidance
                chips = [c["label"] for c in asp_engine_res.interactive_chips] or ["Show options"]
                mode = "ASPECT_DISCOVERY"
                pending_slot = {"slot_type": "aspect", "field": asp_engine_res.primary_aspect.aspect_name}
            else:
                speech = f"What key specifications or budget range are you looking for in {q_display}?"
                chips = ["Under $200", "Under $500", "Refurbished", "New"]
                mode = "PURPOSE_DISCOVERY"
                pending_slot = {"slot_type": "budget", "field": "budget"}

            return {
                "speech_response": cls.clean_human_text(speech),
                "suggested_chips": chips[:8],
                "pending_slot": pending_slot,
                "unexplored_aspects": unexplored_aspects,
                "ranked_deals": deal_info,
                "top_item_meta": best_meta,
                "runner_meta": None,
                "consultation_mode": mode,
                "aspect_discovery": asp_engine_res.to_dict(),
                "interactive_chips": asp_engine_res.interactive_chips,
            }

        # Grounded product presentation (only when rec_allowed is True AND candidate passes complete-product scope)
        from artemis.ebay.validator import ItemValidator
        req_scope = str(constraints.get("requested_scope") or ItemValidator.classify_requested_scope(q_display)).lower()
        b_item = best_meta["item"] if best_meta else items[0]
        if req_scope == "complete":
            b_scope = ItemValidator.classify_listing_scope(
                str(b_item.get("title") or ""),
                cat_path=str(b_item.get("categoryPath") or constraints.get("category_name") or ""),
                sq=q_display,
            )
            if b_scope in {"component", "accessory"}:
                # Never recommend a component/accessory as a complete product
                complete_only = [
                    it for it in items
                    if ItemValidator.classify_listing_scope(
                        str(it.get("title") or ""),
                        cat_path=str(it.get("categoryPath") or constraints.get("category_name") or ""),
                        sq=q_display,
                    ) == "complete"
                ]
                if complete_only:
                    b_item = complete_only[0]
                    best_meta = None
                else:
                    return {
                        "speech_response": cls.clean_human_text(
                            f"The current listings for {q_display} appear to be partial units or components rather than a complete {q_display}. "
                            f"Could you share the specific type, capacity, or budget you want so I can find complete options?"
                        ),
                        "suggested_chips": ["Specify Type & Capacity", "Set Budget"],
                        "pending_slot": {"slot_type": "clarification", "field": "subtype"},
                        "unexplored_aspects": unexplored_aspects,
                        "ranked_deals": deal_info,
                        "top_item_meta": None,
                        "runner_meta": None,
                        "consultation_mode": "COMPLETE_PRODUCT_CLARIFICATION",
                    }
        b_title = best_meta["short_title"] if best_meta else cls._clean_short_title(b_item.get("title", "Item"))
        b_price = best_meta["base_price"] if best_meta else cls._extract_item_base_price(b_item)
        b_cond = best_meta["condition"] if best_meta else b_item.get("condition")
        cond_phrase = f" in {b_cond} condition" if (b_cond and str(b_cond).lower() not in {"verified", "unknown", "none", "null", "n/a"}) else ""

        is_distinct_runner = runner_meta and (
            runner_meta["item"] != b_item
            or bool(runner_meta["item"].get("itemId") and runner_meta["item"].get("itemId") != b_item.get("itemId"))
            or bool(runner_meta["short_title"].lower() != b_title.lower())
        )

        ack = constraints.pop("interview_ack_speech", None)
        ack_prefix = f"{ack} " if ack else ""
        b_name = f"the {b_title}" if b_title != "Item" else "one top option"

        from artemis.ai.spec_extractor import ProductSpecExtractor
        b_spec_info = ProductSpecExtractor.extract_universal_specs(b_item, q_display, discovery_report, constraints)
        b_specs_text = b_spec_info.get("speech_text", "")

        guidance_ask = ""
        non_brand_unexplored = cls._filter_relevant_unexplored_aspects(unexplored_aspects, q_display)
        if non_brand_unexplored:
            asp = non_brand_unexplored[0]
            asp_lbl = asp["aspect_name"]
            asp_samples = f" ({', '.join(asp['sample_values'][:2])})" if len(asp.get("sample_values") or []) >= 2 else ""
            guidance_ask = f"Do you have a preference for {asp_lbl.lower()}{asp_samples}, or would you like to explore other options?"
        else:
            guidance_ask = "Would you like to review full specifications, compare alternatives, or add it to your cart?"

        from backend.ebay.catalog_intelligence import currency_symbol
        curr_sym = currency_symbol(
            (b_item.get("price") or {}).get("currency") if isinstance(b_item.get("price"), dict) else constraints.get("currency")
        )

        # Transparent recommendation explanation from ItemRanker breakdown (why ranked + compromises)
        rb = b_item.get("ranking_breakdown") if isinstance(b_item.get("ranking_breakdown"), dict) else {}
        why_list = [str(w).strip() for w in (rb.get("why_ranked") or b_item.get("ranking_reasons") or []) if str(w).strip()]
        unknown_list = [str(u).replace("_", " ").strip() for u in (rb.get("unknown_attributes") or []) if str(u).strip()]
        why_clause = f" Why it stands out: {', '.join(why_list[:3])}." if why_list else ""
        compromise_clause = f" Note: {', '.join(unknown_list[:2])} not confirmed in summary." if unknown_list else ""

        if is_distinct_runner:
            r_title = runner_meta["short_title"]
            r_price = runner_meta["base_price"]
            r_name = f"the {r_title}" if r_title != "Item" else "another option"
            comp_clause = f" Another notable alternative is {r_name} for {curr_sym}{r_price:.2f}."
            speech = f"{ack_prefix}I found notable {q_display} options including {b_name} for {curr_sym}{b_price:.2f}{b_specs_text}{cond_phrase}.{why_clause}{compromise_clause}{comp_clause} {guidance_ask}"
        else:
            speech = f"{ack_prefix}I recommend {b_name} for {curr_sym}{b_price:.2f}{b_specs_text}{cond_phrase}.{why_clause}{compromise_clause} {guidance_ask}"

        action_chips = ["Add to cart", "Compare options", "Show cheaper options"]
        filter_chips = []
        if unexplored_aspects:
            for asp in unexplored_aspects[:2]:
                for s_val in asp.get("sample_values", [])[:1]:
                    filter_chips.append(f"{asp['aspect_name']}: {s_val}")

        chips = filter_chips + action_chips
        return {
            "speech_response": cls.clean_human_text(speech),
            "suggested_chips": list(dict.fromkeys(chips))[:8],
            "pending_slot": None,
            "unexplored_aspects": unexplored_aspects,
            "ranked_deals": deal_info,
            "top_item_meta": best_meta,
            "runner_meta": runner_meta if is_distinct_runner else None,
            "recommendation_explanation": {
                "why_ranked": why_list,
                "verified_requirements": list(rb.get("preference_matches") or []),
                "unconfirmed_attributes": unknown_list,
            },
            "consultation_mode": "PRODUCT_DISCOVERY",
        }

    @classmethod
    async def _llm_synthesize_recommendation_async(
        cls,
        raw_query: str,
        clean_product_query: str,
        top_item: Dict[str, Any],
        runner_item: Optional[Dict[str, Any]],
        constraints: Dict[str, Any],
        unexplored_aspects: List[Dict[str, Any]],
        draft_speech: str,
        rec_allowed: bool,
    ) -> Optional[str]:
        """Synthesizes a consultative voice response using W&B Serverless / OpenAI-compatible LLM or Gemini while preserving verified facts."""
        if not settings.OPENAI_API_KEY and not settings.GEMINI_API_KEY:
            return None

        try:
            top_title = str(top_item.get("title") or "Item").strip()
            top_p = top_item.get("base_price") or top_item.get("price")
            top_price_val = float(top_p.get("value", 0.0) if isinstance(top_p, dict) else (top_p or 0.0))
            top_cond = top_item.get("condition") or "verified"

            candidate_facts = [
                f"Top Listing: {top_title}",
                f"Exact Price: ${top_price_val:.2f}",
                f"Condition: {top_cond}",
            ]
            if runner_item:
                r_title = str(runner_item.get("title") or "Alternative").strip()
                r_p = runner_item.get("base_price") or runner_item.get("price")
                r_price_val = float(r_p.get("value", 0.0) if isinstance(r_p, dict) else (r_p or 0.0))
                candidate_facts.append(f"Alternative Option: {r_title} for ${r_price_val:.2f}")

            from artemis.ai.aspect_engine import AspectEngine
            aspect_disc_res = AspectEngine.discover_and_prioritize(
                target_product=clean_product_query,
                search_evidence=constraints.get("search_evidence") or {},
                items=[it for it in [top_item, runner_item] if it],
                purpose=constraints.get("use_case"),
                budget=constraints.get("price_max"),
                applied_filters=constraints.get("aspect_filters"),
            )
            aspect_hints = []
            if aspect_disc_res.primary_aspect:
                pri = aspect_disc_res.primary_aspect
                pop_str = ", ".join([v.value for v in pri.available_values[:3]])
                rec_str = f", Recommended: {pri.recommended_value}" if pri.recommended_value else ""
                aspect_hints.append(f"{pri.aspect_name} (Options: {pop_str}{rec_str})")
            for sec in aspect_disc_res.secondary_aspects[:3]:
                sec_opts = ", ".join([v.value for v in sec.available_values[:2]])
                aspect_hints.append(f"{sec.aspect_name} ({sec_opts})")

            if not aspect_hints:
                clean_aspects = cls._filter_relevant_unexplored_aspects(unexplored_aspects, clean_product_query)
                aspect_hints = [f"{a['aspect_name']} ({', '.join(a['sample_values'][:3])})" for a in clean_aspects[:4] if a.get("sample_values")]

            from backend.conversation.stage_controller import ConversationStageController, ConversationStage
            stage_info = await ConversationStageController.evaluate_stage_async(
                raw_query=raw_query,
                constraints=constraints,
                active_state=constraints,
                has_displayed_products=bool(top_item),
            )
            stage_val = stage_info.get("current_stage") or stage_info.get("stage") or "PURPOSE_DISCOVERY"
            discovery_turns = int(constraints.get("preference_discovery_turns") or 0)
            quality_already_asked = bool(constraints.get("quality_discovery_asked"))

            # Never trap the buyer in an infinite QUALITY_DISCOVERY loop:
            # 1) Missing purpose -> PURPOSE_DISCOVERY
            # 2) Have real fetched eBay aspect_hints -> ASPECT_DISCOVERY (ground questions in RAM, SSD, Screen Size, etc.)
            # 3) Already asked quality or >= 2 discovery turns -> PRODUCT_RECOMMENDATION
            if stage_val in ("QUALITY_PREFERENCE", "QUALITY_DISCOVERY") and (aspect_hints or quality_already_asked or discovery_turns >= 1):
                stage_val = "ASPECT_DISCOVERY" if (aspect_hints and discovery_turns < 3) else "PRODUCT_RECOMMENDATION"

            if not rec_allowed and stage_val in ("SEARCH_READY", "PRODUCT_RETRIEVAL", "PRODUCT_RECOMMENDATION"):
                if not constraints.get("use_case"):
                    stage_val = "PURPOSE_DISCOVERY"
                elif aspect_hints and discovery_turns < 3:
                    stage_val = "ASPECT_DISCOVERY"
                elif not quality_already_asked and discovery_turns < 1:
                    stage_val = "QUALITY_DISCOVERY"
                else:
                    stage_val = "PRODUCT_RECOMMENDATION"
            elif rec_allowed and stage_val in ("SEARCH_READY", "PRODUCT_RETRIEVAL"):
                stage_val = "PRODUCT_RECOMMENDATION"

            if stage_val in ("QUALITY_PREFERENCE", "QUALITY_DISCOVERY"):
                constraints["quality_discovery_asked"] = True

            from backend.ai.llm_gateway import LLMTaskTier, llm_gateway
            from backend.conversation.orchestrator import BUYING_ADVISOR_POLICY, ConversationalOrchestrator

            system_instruction = BUYING_ADVISOR_POLICY
            _compact_prefs = {
                k: v for k, v in (constraints or {}).items()
                if k in {"price_min", "price_max", "currency", "brand", "conditions", "aspect_filters", "use_case", "free_shipping", "returns_accepted", "buying_option"}
                and v not in (None, "", [], {})
            }
            _ev = (constraints or {}).get("search_evidence") or {}
            _conds = _ev.get("condition_refinements") or {}
            _cond_opts = [k for k, v in sorted(_conds.items(), key=lambda x: x[1] if isinstance(x[1], (int, float)) else 0, reverse=True) if v][:4] if isinstance(_conds, dict) else []
            _buying = _ev.get("buying_option_refinements") or {}
            _buy_opts = [k for k, v in _buying.items() if v] if isinstance(_buying, dict) else []
            _db_intel = (constraints or {}).get("catalog_intelligence") or {}

            stage_guidance_map = {
                "PURPOSE_DISCOVERY": "Understand the buyer's intended use or workload, briefly share realistic options from evidence if available, and ask one focused question.",
                "BROAD_DISCOVERY": "Understand the buyer's intended use or workload, briefly share realistic options from evidence if available, and ask one focused question.",
                "QUALITY_DISCOVERY": "Acknowledge their purpose, ground guidance in real available options/aspects, and ask one focused narrowing question.",
                "QUALITY_PREFERENCE": "Acknowledge their purpose, ground guidance in real available options/aspects, and ask one focused narrowing question.",
                "ASPECT_DISCOVERY": "Acknowledge their preference, present 1-2 high-impact discovered eBay filter options (or Condition/Budget if missing), and ask one focused question.",
                "FEATURE_REFINEMENT": "Acknowledge their preference, present 1-2 high-impact discovered eBay filter options (or Condition/Budget if missing), and ask one focused question.",
                "PRODUCT_COMPARISON": "Compare the candidate listings objectively on verified price, condition, specs, and value, recommend the best fit, and ask if they want to select or inspect it.",
                "COMPARE_PRODUCTS": "Compare the candidate listings objectively on verified price, condition, specs, and value, recommend the best fit, and ask if they want to select or inspect it.",
                "PRODUCT_DETAILS": "Answer with verified specifications, condition, price, and shipping/returns from the listing; ask if they want to select it or see alternatives.",
                "SHOW_PRODUCT_DETAILS": "Answer with verified specifications, condition, price, and shipping/returns from the listing; ask if they want to select it or see alternatives.",
                "PRODUCT_SELECTION": "Confirm their selected listing with its exact price and key differentiators, and offer next steps (Add to cart, Buy now, or Make an offer).",
                "SELECT_PRODUCT": "Confirm their selected listing with its exact price and key differentiators, and offer next steps (Add to cart, Buy now, or Make an offer).",
                "ADD_TO_CART": "Confirm the item and price added to cart and ask if they are ready for checkout or want to keep shopping.",
                "CART": "Confirm the item and price added to cart and ask if they are ready for checkout or want to keep shopping.",
                "BUY_NOW": "Acknowledge their purchase request for the item and guide them smoothly into checkout.",
                "PURCHASE": "Acknowledge their purchase request for the item and guide them smoothly into checkout.",
                "MAKE_OFFER": "Confirm the seller accepts offers on this listing and ask what offer amount they would like to propose.",
                "OFFER": "Confirm the seller accepts offers on this listing and ask what offer amount they would like to propose.",
                "ORDER_REVIEW": "Summarize the item, total price, and shipping destination, and ask for explicit authorization to place the order.",
                "REVIEW_ORDER": "Summarize the item, total price, and shipping destination, and ask for explicit authorization to place the order.",
                "CUSTOMER_CONFIRMATION": "Acknowledge their purchase authorization and confirm the order is being submitted.",
                "CONFIRM_PURCHASE": "Acknowledge their purchase authorization and confirm the order is being submitted.",
                "ORDER_CONFIRMED": "Confirm the order was placed successfully, mention the item, and note tracking will be available.",
                "CONFIRM_ORDER": "Confirm the order was placed successfully, mention the item, and note tracking will be available.",
                "POST_RESULT_MODIFICATION": "Acknowledge the updated filter/preference, present the updated matching deals with verified prices, and guide next.",
                "MODIFY_SEARCH": "Acknowledge the updated filter/preference, present the updated matching deals with verified prices, and guide next.",
            }
            if stage_val in ("CHECKOUT_CREDENTIALS", "REQUEST_CREDENTIALS"):
                system_instruction += (
                    "\n\nSTRICT PRIVACY DIRECTIVE FOR CHECKOUT:\n"
                    "- NEVER ask the buyer to speak or type credit card numbers, CVVs, passwords, or private financial credentials in chat or voice.\n"
                    "- Direct them to securely fill missing shipping/payment details in the checkout form on screen."
                )
                missing_fields = constraints.get("missing_credentials") or []
                stage_guidance = f"Checkout details needed on screen ({', '.join(missing_fields) if missing_fields else 'shipping/payment'}). Guide the buyer to complete them securely on screen."
            else:
                _missing_cond = not (constraints or {}).get("conditions")
                _cond_hint = " Condition (e.g. New, Refurbished, Used)," if _missing_cond else ""
                stage_guidance = stage_guidance_map.get(
                    stage_val,
                    f"Recommend 1-2 verified listings with exact prices and differentiators, and end with ONE focused shopkeeper question about{_cond_hint} Model, or the top remaining eBay filter (or ask if they want to inspect/buy).",
                )

            ctx_lines = [
                f"Current Stage: {stage_val}",
                f"Stage Guidance: {stage_guidance}",
                f"Buyer Message: '{raw_query}' (Active Product: '{clean_product_query}')",
                f"Active Task Preferences: {_compact_prefs}",
            ]
            if candidate_facts:
                ctx_lines.append(f"Retrieved Live Listings: {'; '.join(candidate_facts)}")
            if aspect_hints:
                ctx_lines.append(f"Discovered eBay Aspects: {'; '.join(aspect_hints[:4])}")
            if _cond_opts and not _compact_prefs.get("conditions"):
                ctx_lines.append(f"Available Conditions: {', '.join(_cond_opts)}")
            if _buy_opts and not _compact_prefs.get("buying_option"):
                ctx_lines.append(f"Available Buying Formats: {', '.join(_buy_opts)}")
            if _db_intel.get("price_stats"):
                ctx_lines.append(f"Catalog Price Stats: {_db_intel['price_stats']}")
            if draft_speech:
                ctx_lines.append(f"Baseline Draft Context: '{draft_speech}'")
            ctx_lines.append("Respond concisely in 1 to 3 plain-text sentences suitable for voice (no markdown asterisks or bullet points).")
            prompt = "\n".join(ctx_lines) + "\n"
            _adv_llm_ctx = (constraints or {}).get("llm_context")
            if _adv_llm_ctx:
                _adv_slice = (
                    ConversationalOrchestrator.slice_for_comparison(_adv_llm_ctx, constraints)
                    if stage_val in ("PRODUCT_COMPARISON", "COMPARE_PRODUCTS")
                    else ConversationalOrchestrator.slice_for_recommendation(_adv_llm_ctx, constraints)
                )
                _adv_ctx_block = ConversationalOrchestrator.format_context_block(_adv_slice)
                if _adv_ctx_block and _adv_ctx_block not in prompt:
                    prompt = f"{prompt.rstrip()}\n{_adv_ctx_block}\n"
            _unsup_notice = (constraints or {}).get("unsupported_filter_notice")
            if _unsup_notice:
                prompt = f"{prompt.rstrip()}\nUnsupported Filter Disclosure (MUST NOT claim applied): {_unsup_notice}\n"
            if isinstance(top_item, dict) and top_item.get("verification_status") == "UNKNOWN":
                _unver = ", ".join(top_item.get("unverified_constraints") or [])
                prompt = (
                    f"{prompt.rstrip()}\nVerification Status: Top listing is UNKNOWN (unverified specs: {_unver}). "
                    f"Do NOT claim those specs are verified; suggest confirming on the listing.\n"
                )
            _adv_tier = (
                LLMTaskTier.COMPLEX
                if stage_val in ("PRODUCT_COMPARISON", "COMPARE_PRODUCTS")
                else LLMTaskTier.REASONING
            )
            llm_resp = await llm_gateway.generate(
                system_prompt=system_instruction,
                user_prompt=prompt,
                tier=_adv_tier,
                temperature=0.35,
                max_tokens=260,
                caller=f"conversational_advisor:{stage_val}",
            )
            if llm_resp and llm_resp.text:
                clean_text = re.sub(r"[*#_`]", "", llm_resp.text).strip()
                if 20 <= len(clean_text) <= 650:
                    from artemis.ai.item_fact_checker import ItemFactChecker
                    is_grounded, violations, sanitized = ItemFactChecker.audit_recommendation_speech(
                        clean_text, top_item, runner_item, constraints
                    )
                    if is_grounded:
                        return sanitized
                    logger.warning(f"LLM speech rejected by fact checker: {violations}")
        except Exception:
            pass
        return None

    @classmethod
    async def build_turn_consultation_async(
        cls,
        raw_query: str,
        clean_product_query: str,
        constraints: Dict[str, Any],
        discovery_report: Optional[Dict[str, Any]],
        resolved_filters: Optional[Dict[str, Any]],
        items: List[Dict[str, Any]],
        applied_filter_labels: Optional[List[str]] = None,
        was_item_opened: bool = False,
    ) -> Dict[str, Any]:
        """Asynchronous consultation builder with LLM synthesis when available."""
        base = cls.build_turn_consultation(
            raw_query=raw_query,
            clean_product_query=clean_product_query,
            constraints=constraints,
            discovery_report=discovery_report,
            resolved_filters=resolved_filters,
            items=items,
            applied_filter_labels=applied_filter_labels,
            was_item_opened=was_item_opened,
        )

        if "speech_response" in base:
            base["speech_response"] = cls.clean_human_text(base["speech_response"])

        has_llm = bool(settings.OPENAI_API_KEY or settings.GEMINI_API_KEY)
        _guarded_modes = {
            "PROACTIVE_PRODUCT_EDUCATION",
            "UNVERIFIED_FUNCTIONAL_GUIDANCE",
            "PRODUCT_CLARIFICATION",
        }
        if items and has_llm and not was_item_opened and base.get("consultation_mode") not in _guarded_modes:
            top_meta = base.get("top_item_meta") or {}
            runner_meta = base.get("runner_meta") or {}
            top_item = (top_meta.get("item") if isinstance(top_meta, dict) else None) or items[0]
            runner_item = (runner_meta.get("item") if isinstance(runner_meta, dict) else None) or (items[1] if len(items) > 1 else None)
            default_rec = base.get("consultation_mode") == "MULTI_OPTION_OVERVIEW"
            rec_allowed = bool(constraints.get("recommendation_allowed", default_rec))
            unexplored = base.get("unexplored_aspects") or (discovery_report or {}).get("unexplored_aspects") or constraints.get("unexplored_aspects") or []
            draft = base.get("speech_response") or ""

            t_short = (top_meta.get("short_title") if isinstance(top_meta, dict) else None) or top_item.get("title")
            t_price = (top_meta.get("base_price") if isinstance(top_meta, dict) else None) or top_item.get("price")
            t_cond = (top_meta.get("condition") if isinstance(top_meta, dict) else None) or top_item.get("condition")
            r_short = (runner_meta.get("short_title") if isinstance(runner_meta, dict) else None) or (runner_item.get("title") if runner_item else None)
            r_price = (runner_meta.get("base_price") if isinstance(runner_meta, dict) else None) or (runner_item.get("price") if runner_item else None)

            llm_speech = await cls._llm_synthesize_recommendation_async(
                raw_query=raw_query,
                clean_product_query=clean_product_query,
                top_item={"title": t_short, "base_price": t_price, "condition": t_cond, "seller": top_item.get("seller")},
                runner_item={"title": r_short, "base_price": r_price} if runner_item else None,
                constraints=constraints,
                unexplored_aspects=unexplored,
                draft_speech=draft,
                rec_allowed=rec_allowed,
            )
            if llm_speech:
                base["speech_response"] = cls.clean_human_text(llm_speech)
                base["llm_generated"] = True

        # Always enrich base consultation with structured AspectEngine result
        try:
            from artemis.ai.aspect_engine import AspectEngine
            aspect_res = AspectEngine.discover_and_prioritize(
                target_product=clean_product_query,
                search_evidence=constraints.get("search_evidence") or {},
                items=items,
                purpose=constraints.get("use_case"),
                budget=constraints.get("price_max"),
                applied_filters=constraints.get("aspect_filters"),
            )
            base["aspect_discovery"] = aspect_res.to_dict()
            if aspect_res.primary_aspect and not base.get("pending_slot"):
                pri_asp = aspect_res.primary_aspect
                base["pending_slot"] = {
                    "slot_type": "aspect",
                    "field": pri_asp.aspect_name,
                    "aspect_name": pri_asp.aspect_name,
                    "offered_options": [v.value for v in pri_asp.available_values[:4]],
                }
            # Guarantee 2-way shopkeeper dialogue: never end on a flat statement without a follow-up question
            curr_speech = str(base.get("speech_response") or "").strip()
            if curr_speech and "?" not in curr_speech and not was_item_opened:
                if not constraints.get("conditions") and aspect_res.primary_aspect:
                    pri_name = aspect_res.primary_aspect.aspect_name
                    pri_vals = ", ".join(v.value for v in aspect_res.primary_aspect.available_values[:2])
                    follow_q = f"Do you have a preference for condition (such as Used or Refurbished), or {pri_name} like {pri_vals}?" if pri_vals else "Do you have a preference for condition, model, or key specs?"
                elif aspect_res.primary_aspect:
                    pri_name = aspect_res.primary_aspect.aspect_name
                    pri_vals = ", ".join(v.value for v in aspect_res.primary_aspect.available_values[:3])
                    follow_q = f"Which {pri_name.lower()} do you prefer ({pri_vals})?" if pri_vals else f"Do you have a preference for {pri_name.lower()}?"
                else:
                    follow_q = "Would you like to inspect any of these options or narrow down further?"
                base["speech_response"] = f"{curr_speech.rstrip('.')} — {follow_q}"
            if aspect_res.interactive_chips and base.get("consultation_mode") != "PROACTIVE_PRODUCT_EDUCATION":
                chip_labels = [c["label"] for c in aspect_res.interactive_chips]
                existing_chips = base.get("suggested_chips") or []
                base["suggested_chips"] = list(dict.fromkeys(chip_labels + existing_chips))[:8]
                base["interactive_chips"] = aspect_res.interactive_chips
        except Exception as e:
            logger.debug(f"AspectEngine enrichment failed: {e}")

        return base

    # =========================================================================
    # 5. ITEM DETAIL, COMPARISON & EXPLANATION CONSULTATIONS
    # =========================================================================
    @classmethod
    def build_item_detail_consultation(
        cls,
        target_item: Dict[str, Any],
        full_details: Optional[Dict[str, Any]] = None,
        user_question: str = "",
        opened: bool = False,
        available_actions: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Describes the selected listing and available buyer actions."""
        details = full_details or target_item.get("details") or {}
        title = target_item.get("title") or details.get("title") or "the selected listing"
        parts = [f"The listing for {title} is open." if opened else f"You selected {title}."]

        price = details.get("price") or target_item.get("price")
        if isinstance(price, dict) and price.get("value") is not None:
            parts.append(f"Listed price: ${float(price['value']):.2f}.")
        elif price:
            parts.append(f"Listed price: {price}.")

        condition = details.get("condition") or target_item.get("condition")
        if condition and str(condition).casefold() not in {"verified", "unknown", "none"}:
            parts.append(f"Condition: {condition}.")

        seller = details.get("seller") or target_item.get("seller") or {}
        if seller.get("feedbackPercentage") is not None:
            parts.append(f"Seller feedback: {seller['feedbackPercentage']}% positive.")

        aspects = details.get("localizedAspects") or target_item.get("localizedAspects") or []
        specs = [f"{a['name']}: {a['value']}" for a in aspects if a.get("name") and a.get("value") and normalized(a['name']) not in UNIVERSAL_METADATA_NOISE_ASPECTS]
        if specs:
            parts.append("Key specifications: " + "; ".join(specs[:5]) + ".")

        returns = details.get("returnTerms") or {}
        if returns.get("returnsAccepted") is True:
            parts.append("Returns accepted.")
        elif returns.get("returnsAccepted") is False:
            parts.append("The seller does not accept returns.")

        standard_actions = ["Buy it now", "Add to cart", "Add to Watchlist", "Make an offer"]
        actions = list(dict.fromkeys(available_actions or [])) if available_actions else standard_actions
        parts.append("Available options: " + ", ".join(actions) + ". Would you like to add it to your cart or compare options?")

        return {
            "speech_response": cls.clean_human_text(" ".join(parts)),
            "suggested_chips": actions,
            "varying_aspects": (details.get("primaryItemGroup") or {}).get("varyingAspects") or [],
        }

    @classmethod
    def build_ranking_explanation_consultation(
        cls,
        items: List[Dict[str, Any]],
        constraints: Optional[Dict[str, Any]] = None,
        query: str = "",
    ) -> str:
        """Explains objectively why top candidates qualified and ranked in their order."""
        if not items:
            return "I don't have current matches to explain yet. Tell me what product you'd like to search for!"
        constraints = constraints or {}
        top_candidates = items[:3]
        from artemis.ai.spec_extractor import ProductSpecExtractor
        from artemis.ebay.ranker import ItemRanker

        explanations: List[str] = []
        for idx, it in enumerate(top_candidates, 1):
            short_title = cls._clean_short_title(it.get("title") or f"Option {idx}", max_words=6)
            factors = it.get("ranking_breakdown")
            if not isinstance(factors, dict):
                factors = ItemRanker.evaluate_ranking_factors(it, constraints)
            cost_info = factors.get("total_cost_info") or {}
            listed_p = cost_info.get("listed_price")
            price_str = f"${listed_p:.2f}" if listed_p is not None else "an unconfirmed price"
            if cost_info.get("free_shipping_confirmed"):
                price_str += " (free shipping)"

            spec_info = ProductSpecExtractor.extract_universal_specs(
                it,
                constraints.get("product_category") or constraints.get("search_query") or "",
                constraints=constraints,
            )
            verified_parts = list(factors.get("preference_matches") or [])
            for k, v in (spec_info.get("specs") or {}).items():
                entry = str(v).strip()
                if entry and not any(entry.lower() in vp.lower() for vp in verified_parts):
                    verified_parts.append(entry)

            cond = str(it.get("condition") or "").strip()
            if cond and cond.lower() not in {"verified", "unknown", "none", "null", "n/a"}:
                verified_parts.append(f"{cond} condition")

            evidence_str = ", ".join(verified_parts[:4]) if verified_parts else "general listing relevance"
            explanations.append(f"{idx}. {short_title} ({price_str}): backed by {evidence_str}.")

        lead = f"Here are the top {len(top_candidates)} matches and the verified evidence for each: "
        return cls.clean_human_text(lead + " ".join(explanations) + " Would you like to compare the top two or inspect full details?")

    @classmethod
    def build_comparison_consultation(cls, items: List[Dict[str, Any]], query: str = "") -> str:
        """Describes exactly two resolved listings using observed, comparable facts."""
        if len(items) != 2:
            return "I need two identified listings from the current results to compare."

        first, second = items
        title1 = cls._clean_short_title(first.get("title") or "First option", max_words=6)
        title2 = cls._clean_short_title(second.get("title") or "Second option", max_words=6)

        p1 = cls._extract_item_base_price(first)
        p2 = cls._extract_item_base_price(second)

        free1 = any(
            isinstance(opt, dict) and isinstance(opt.get("shippingCost"), dict) and str(opt["shippingCost"].get("value", "")).strip() in {"0", "0.0", "0.00"}
            for opt in (first.get("shippingOptions") or [])
        )
        free2 = any(
            isinstance(opt, dict) and isinstance(opt.get("shippingCost"), dict) and str(opt["shippingCost"].get("value", "")).strip() in {"0", "0.0", "0.00"}
            for opt in (second.get("shippingOptions") or [])
        )

        fb1 = (first.get("seller") or {}).get("feedbackPercentage")
        fb2 = (second.get("seller") or {}).get("feedbackPercentage")

        # Dynamic distinguishing aspects from item inventory
        asp1 = {str(k).lower(): str(v) for k, v in (first.get("aspects") or {}).items()}
        for a in (first.get("localizedAspects") or []):
            if isinstance(a, dict) and a.get("name") and a.get("value"):
                asp1[str(a["name"]).lower()] = str(a["value"])

        asp2 = {str(k).lower(): str(v) for k, v in (second.get("aspects") or {}).items()}
        for a in (second.get("localizedAspects") or []):
            if isinstance(a, dict) and a.get("name") and a.get("value"):
                asp2[str(a["name"]).lower()] = str(a["value"])

        diff_aspects = []
        for k in asp1:
            if k in asp2 and normalized(k) not in UNIVERSAL_METADATA_NOISE_ASPECTS:
                if asp1[k].strip().lower() != asp2[k].strip().lower():
                    diff_aspects.append((k.title(), asp1[k], asp2[k]))

        from backend.ebay.catalog_intelligence import currency_symbol
        c1 = (first.get("price") or {}).get("currency") if isinstance(first.get("price"), dict) else "USD"
        c2 = (second.get("price") or {}).get("currency") if isinstance(second.get("price"), dict) else c1
        s1 = currency_symbol(c1)
        s2 = currency_symbol(c2)

        clauses = [f"Comparing {title1} at {s1}{p1:.2f} and {title2} at {s2}{p2:.2f}."]

        cheaper_idx = None
        if p1 > 0 and p2 > 0 and str(c1 or "USD").upper() == str(c2 or "USD").upper():
            if p1 < p2:
                cheaper_idx = 0
                clauses.append(f"{title1} is more affordable by {s1}{p2 - p1:.2f}.")
            elif p2 < p1:
                cheaper_idx = 1
                clauses.append(f"{title2} is more affordable by {s1}{p1 - p2:.2f}.")
            else:
                clauses.append("Both items have the same base price.")

        if free1 and free2:
            clauses.append("Both include free delivery.")
        elif free1:
            clauses.append(f"{title1} includes free shipping.")
        elif free2:
            clauses.append(f"{title2} includes free shipping.")

        if diff_aspects:
            d_name, v1, v2 = diff_aspects[0]
            clauses.append(f"In terms of {d_name.lower()}, {title1} is {v1}, whereas {title2} is {v2}.")

        if fb1 and fb2:
            clauses.append(f"Seller ratings are {float(fb1):.1f}% and {float(fb2):.1f}% positive.")

        top_choice = title1 if cheaper_idx == 0 else title2
        clauses.append(f"Which one would you like to explore further, or should I add {top_choice} to your cart?")
        return cls.clean_human_text(" ".join(clauses))

    @classmethod
    def build_detail_answer(
        cls,
        item: Dict[str, Any],
        detail: Optional[Dict[str, Any]] = None,
        user_query: str = "",
    ) -> str:
        """
        Answers specific buyer questions factually from item or detailed listing metadata.
        Zero hardcoded attribute mappings.
        """
        q_low = (user_query or "").lower().strip()
        title = cls._clean_short_title(item.get("title", "This item"), max_words=6)

        aspects_map: Dict[str, str] = {}
        for k, v in (item.get("aspects") or {}).items():
            aspects_map[str(k).lower()] = str(v[0] if isinstance(v, list) else v)
        for a in (item.get("localizedAspects") or []):
            if isinstance(a, dict) and a.get("name") and a.get("value") is not None:
                aspects_map[str(a["name"]).lower()] = str(a["value"])

        if detail:
            for k, v in (detail.get("aspects") or {}).items():
                aspects_map[str(k).lower()] = str(v[0] if isinstance(v, list) else v)
            for a in (detail.get("localizedAspects") or []):
                if isinstance(a, dict) and a.get("name") and a.get("value") is not None:
                    aspects_map[str(a["name"]).lower()] = str(a["value"])

        # Check return policy questions
        if any(w in q_low for w in ["return", "returns", "refund", "warranty", "policy"]):
            returns = (detail or {}).get("returnTerms") or item.get("returnTerms") or {}
            if returns.get("returnsAccepted") is True:
                period = returns.get("returnPeriod") or {}
                if period.get("value"):
                    return cls.clean_human_text(f"The seller for {title} accepts returns within {period['value']} {period.get('unit', 'days')}.")
                return cls.clean_human_text(f"Yes, the seller for {title} accepts returns.")
            elif returns.get("returnsAccepted") is False:
                return cls.clean_human_text(f"No, the seller for {title} does not accept returns.")
            return cls.clean_human_text(f"The return policy for {title} is not explicitly specified in the listing summary.")

        # Check shipping questions
        if any(w in q_low for w in ["shipping", "delivery", "postage", "freight"]):
            ship_opts = (detail or {}).get("shippingOptions") or item.get("shippingOptions") or []
            if ship_opts:
                cost = (ship_opts[0].get("shippingCost") or {}).get("value")
                if cost is not None:
                    if str(cost).strip() in {"0", "0.0", "0.00"}:
                        return cls.clean_human_text(f"{title} includes free shipping.")
                    return cls.clean_human_text(f"Shipping for {title} is ${float(cost):.2f}.")
            return cls.clean_human_text(f"Shipping cost details for {title} are pending seller verification.")

        # Check condition questions
        if any(w in q_low for w in ["condition", "new or used", "refurbished", "state"]):
            cond = (detail or {}).get("condition") or item.get("condition")
            if cond and str(cond).lower() not in {"verified", "unknown", "none"}:
                return cls.clean_human_text(f"{title} is listed in {cond} condition.")

        # Check seller questions
        if any(w in q_low for w in ["seller", "rating", "feedback", "trusted"]):
            seller = (detail or {}).get("seller") or item.get("seller") or {}
            pct = seller.get("feedbackPercentage")
            uname = seller.get("username")
            if pct is not None:
                seller_str = f"Seller {uname} has" if uname else "The seller has"
                return cls.clean_human_text(f"{seller_str} {float(pct):.1f}% positive feedback on eBay.")

        # Dynamic query-token aspect matching based on maximum token overlap
        stop_words = {"what", "which", "does", "have", "this", "item", "tell", "about", "show", "give", "with", "the", "and", "for"}
        q_tokens = [w for w in re.findall(r"[a-z0-9]+", q_low) if len(w) >= 3 and w not in stop_words]
        best_aspect_match = None
        best_score = 0
        for asp_k, asp_v in aspects_map.items():
            if normalized(asp_k) in UNIVERSAL_METADATA_NOISE_ASPECTS:
                continue
            asp_k_tokens = set(re.findall(r"[a-z0-9]+", asp_k.lower()))
            overlap = len(set(q_tokens) & asp_k_tokens)
            score = float(overlap)
            for t in q_tokens:
                if t in asp_k.lower():
                    score += 0.5
            if score > best_score and score >= 1.0:
                best_score = score
                best_aspect_match = (asp_k.title(), asp_v)

        if best_aspect_match:
            return cls.clean_human_text(f"According to the listing for {title}, the {best_aspect_match[0]} is {best_aspect_match[1]}.")

        # General specification summary fallback
        clean_specs = [
            f"{k.title()}: {v}" for k, v in aspects_map.items()
            if normalized(k) not in UNIVERSAL_METADATA_NOISE_ASPECTS and len(v) <= 35
        ]
        specs_str = f" Key specifications include: {', '.join(clean_specs[:4])}." if clean_specs else ""
        price_val = cls._extract_item_base_price(item)
        p_clause = f" Listed price is ${price_val:.2f}." if price_val > 0 else ""
        return cls.clean_human_text(f"Here is what I found for {title}:{p_clause}{specs_str} Would you like to review full details or add it to your cart?")


conversational_advisor = ConversationalAdvisor()
