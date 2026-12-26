"""Item Fact Checker (Phase 4 Grounding & Anti-Hallucination Guard).

Audits synthesized LLM consultation and recommendation speech against
authoritative listing facts (price, condition, seller, shipping, and core specs).
Rejects or sanitizes any hallucinated claims before text is delivered to the user.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


class ItemFactChecker:
    """Verifies that LLM-generated speech text strictly adheres to candidate facts."""

    @classmethod
    def audit_recommendation_speech(
        cls,
        speech_text: str,
        top_item: Dict[str, Any],
        runner_item: Optional[Dict[str, Any]] = None,
        constraints: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, List[str], str]:
        """
        Audits synthesized recommendation text against verified listing data.
        Returns: (is_grounded: bool, violations: List[str], sanitized_speech: str)
        """
        violations: List[str] = []
        if not speech_text or not isinstance(speech_text, str):
            return False, ["Empty speech text"], ""

        # 1. Clean markdown formatting
        sanitized = re.sub(r"[\*#_`]", "", speech_text).strip()

        # 2. Price Accuracy Check
        top_p = top_item.get("base_price") or top_item.get("price") if top_item else None
        top_price_val = float(top_p.get("value", 0.0) if isinstance(top_p, dict) else (top_p or 0.0))

        runner_price_val = None
        if runner_item:
            rp = runner_item.get("base_price") or runner_item.get("price")
            runner_price_val = float(rp.get("value", 0.0) if isinstance(rp, dict) else (rp or 0.0))

        # Collect candidate prices across all available candidate items
        candidate_prices = set()
        if top_price_val > 0:
            candidate_prices.add(top_price_val)
        if runner_price_val and runner_price_val > 0:
            candidate_prices.add(runner_price_val)

        c = constraints or {}
        other_items = c.get("items") or c.get("candidate_items") or c.get("consultation_items") or []
        for it in other_items:
            if isinstance(it, dict):
                ip = it.get("base_price") or it.get("price")
                try:
                    val_p = float(ip.get("value", 0.0) if isinstance(ip, dict) else (ip or 0.0))
                    if val_p > 0:
                        candidate_prices.add(val_p)
                except (ValueError, TypeError):
                    pass

        budget = float(c.get("price_max") or c.get("soft_price_target") or c.get("budget") or 0.0)
        if budget > 0:
            candidate_prices.add(budget)

        # Extract all dollar prices in the text (e.g. $299.99, $299, $14.99)
        price_matches = re.findall(r"\$\s*(\d+(?:\.\d{2})?)", sanitized)
        for pm in price_matches:
            val = float(pm)
            is_match = any(abs(val - cp) < 0.05 for cp in candidate_prices)
            if not is_match:
                violations.append(f"Price ${val:.2f} in speech does not match any candidate listing price or budget")

        # 2B. Product Name & Series Grounding Check
        # Disallow invented model/series names not grounded in candidate facts (e.g. 'Adidas Warm')
        candidate_titles = []
        if top_item and top_item.get("title"):
            candidate_titles.append(str(top_item["title"]).lower())
        if runner_item and runner_item.get("title"):
            candidate_titles.append(str(runner_item["title"]).lower())
        for it in other_items:
            if isinstance(it, dict) and it.get("title"):
                candidate_titles.append(str(it["title"]).lower())
        combined_titles_text = " ".join(candidate_titles)

        our_claims = re.findall(
            r"\b(?:our|the)\s+([A-Z][a-zA-Z0-9\s\-]+?)\s+(?:shoes?|boots?|sneakers?|phones?|laptops?|jackets?|chairs?|products?|models?|options?)\b",
            sanitized,
        )
        for claim in our_claims:
            claim_clean = claim.strip().lower()
            tokens = [
                t for t in claim_clean.split()
                if t not in ("adidas", "nike", "samsung", "apple", "shoes", "phone", "laptop", "jacket", "chair", "new", "best", "great", "top", "good")
            ]
            if tokens and not any(all(t in title for t in tokens) for title in candidate_titles):
                violations.append(f"Product model or series '{claim}' claimed in speech is not present in candidate listings")

        # 3. Condition Integrity Check
        top_cond = str(top_item.get("condition") or "").lower()
        if any(c in top_cond for c in ("used", "pre-owned", "refurbished", "for parts")):
            if re.search(r"\bbrand\s+new\b", sanitized.lower()):
                violations.append(f"Listing condition is '{top_cond}', but speech claimed 'brand new'")

        # 4. Shipping Integrity Check
        rb = top_item.get("ranking_breakdown") if isinstance(top_item.get("ranking_breakdown"), dict) else {}
        cost_info = rb.get("total_cost_info") or {}
        is_free_ship = bool(cost_info.get("free_shipping_confirmed") or top_item.get("free_shipping"))
        has_ship_cost = bool(cost_info.get("shipping_cost") and float(cost_info.get("shipping_cost", 0)) > 0)
        if has_ship_cost and not is_free_ship:
            if re.search(r"\bfree\s+shipping\b", sanitized.lower()):
                violations.append("Listing charges shipping, but speech claimed 'free shipping'")

        # 5. Tentative recommendation check (never push to buy/cart or make verified recommendation claims if rec_allowed=False)
        rec_allowed = bool((constraints or {}).get("recommendation_allowed", True))
        is_unverified = bool((constraints or {}).get("unverified_functional_fallback"))
        if not rec_allowed or is_unverified:
            if re.search(r"\b(?:add\s+(?:it\s+)?to\s+(?:your\s+)?cart|buy\s+(?:it\s+)?now)\b", sanitized.lower()):
                violations.append("Recommendation is tentative, but speech pushed add-to-cart/buy-now")
                # Sanitize out the cart push
                sanitized = re.sub(
                    r"\b(?:Would you like to )?(?:add\s+(?:it\s+)?to\s+(?:your\s+)?cart|buy\s+(?:it\s+)?now)[^.?!]*[.?!]?",
                    "Would you like to explore details on these options?",
                    sanitized,
                    flags=re.IGNORECASE,
                ).strip()
            if is_unverified and re.search(r"\b(?:is\s+a\s+great\s+option\s+for|designed\s+for|perfect\s+for|recommend\s+(?:these|this))\b", sanitized.lower()):
                violations.append("Candidate listings are unverified for functional purpose, but speech asserted verified recommendation")

        # 6. Seller Reputation Integrity Check (prevent ungrounded 'top-rated seller' claims)
        top_seller = top_item.get("seller") or {}
        seller_pct_val = None
        try:
            sp = top_seller.get("feedbackPercentage") or top_item.get("seller_pct")
            if sp is not None:
                seller_pct_val = float(sp)
        except (ValueError, TypeError):
            pass
        seller_score_val = None
        try:
            ss = top_seller.get("feedbackScore")
            if ss is not None:
                seller_score_val = int(ss)
        except (ValueError, TypeError):
            pass
        is_top_rated = bool(
            top_item.get("topRatedBuyingExperience")
            or (seller_pct_val and seller_pct_val >= 98.0 and seller_score_val and seller_score_val >= 100)
        )
        if re.search(r"\b(?:from\s+a\s+)?top[- ]rated\s+seller\b", sanitized.lower()):
            if not is_top_rated or not rec_allowed:
                violations.append("Speech claimed 'top-rated seller', but seller status is unconfirmed")
                sanitized = re.sub(r"\bfrom a top[- ]rated seller\b", "from an eBay seller", sanitized, flags=re.IGNORECASE)
                sanitized = re.sub(r"\btop[- ]rated seller\b", "seller", sanitized, flags=re.IGNORECASE)

        is_grounded = len(violations) == 0
        return is_grounded, violations, sanitized

    @classmethod
    def evaluate_functional_verdicts(
        cls,
        items: List[Dict[str, Any]],
        requirements: List[Dict[str, Any]],
        task_id: str = "",
        search_fingerprint: str = "",
    ) -> Dict[str, Dict[str, Dict[str, Any]]]:
        """
        Evaluates listing evidence for mandatory functional requirements.
        Returns a mapping of item_id -> requirement_id -> verdict dict.
        Missing or unconfirmed evidence yields UNKNOWN, never MATCH.
        """
        verdicts: Dict[str, Dict[str, Dict[str, Any]]] = {}
        task_id = str(task_id or "task-eval")
        search_fingerprint = str(search_fingerprint or "fp-eval")

        hard_func_reqs = [
            r for r in requirements
            if isinstance(r, dict)
            and (
                r.get("semantic_role") in ("functional", "environmental", "use_case")
                or r.get("field") in ("functional_requirement", "environmental_context", "use_case", "intended_use")
            )
            and r.get("strength", "hard") == "hard"
        ]
        if not hard_func_reqs:
            return verdicts

        for item in items:
            iid = str(item.get("itemId") or item.get("item_id") or item.get("id") or "").strip()
            if not iid:
                continue
            item_verdicts = verdicts.setdefault(iid, {})

            # Aggregate all factual text from listing
            title = str(item.get("title") or "").lower()
            desc = str(item.get("shortDescription") or item.get("description") or "").lower()
            aspects = item.get("localizedAspects") or item.get("aspects") or {}
            aspect_texts = []
            if isinstance(aspects, list):
                for a in aspects:
                    if isinstance(a, dict):
                        n = str(a.get("name") or a.get("localizedAspectName") or "")
                        v = str(a.get("value") or a.get("localizedAspectValue") or "")
                        aspect_texts.append(f"{n}: {v}".lower())
            elif isinstance(aspects, dict):
                for k, v in aspects.items():
                    v_str = ", ".join(v) if isinstance(v, list) else str(v)
                    aspect_texts.append(f"{k}: {v_str}".lower())
            all_aspect_str = " ".join(aspect_texts)
            cats = [str(c.get("categoryName") or "").lower() for c in (item.get("categories") or []) if isinstance(c, dict)]
            cat_str = " ".join(cats)

            for req in hard_func_reqs:
                req_id = req.get("requirement_id") or req.get("id")
                if not req_id:
                    continue

                fn_val = str(req.get("value") or req.get("source_text") or "").strip().lower()
                fn_val_clean = re.sub(r"^(?:for|to|with)\s+", "", fn_val).strip()

                status = "UNKNOWN"
                evidence_source = None

                # Check for explicit contradictions first
                contradiction_patterns = [
                    rf"\b(?:no|without|not)\s+{re.escape(fn_val_clean)}\b",
                    rf"\bnon[- ]{re.escape(fn_val_clean)}\b",
                ]
                if any(re.search(p, title) or re.search(p, desc) or re.search(p, all_aspect_str) for p in contradiction_patterns):
                    status = "CONTRADICTION"
                    evidence_source = "contradiction_statement"
                else:
                    # Generic semantic functional keywords for matching
                    # 1. Exact phrase in aspects, title, or description
                    if fn_val_clean and re.search(r"\b" + re.escape(fn_val_clean) + r"\b", all_aspect_str):
                        status = "MATCH"
                        evidence_source = "localizedAspects"
                    elif fn_val_clean and re.search(r"\b" + re.escape(fn_val_clean) + r"\b", title):
                        status = "MATCH"
                        evidence_source = "title"
                    elif fn_val_clean and re.search(r"\b" + re.escape(fn_val_clean) + r"\b", desc):
                        status = "MATCH"
                        evidence_source = "description"
                    else:
                        # 2. Specific functional capability verification (listing-stated claims)
                        tokens = [t for t in re.findall(r"[a-z0-9]+", fn_val_clean) if len(t) > 2]
                        if "sun" in tokens and any(t in tokens for t in ("safe", "safety", "protect", "protection", "block", "guard")):
                            # Explicit protective capability claims (UV400, UV protection, 100% UV, Sun protection, UVA/UVB)
                            uv_spec_pat = r"\b(?:uv\s*400|uv\s*protection|100%\s*uv|uva\s*/?\s*uvb|uv\s*blocking|uv\s*block|sun\s*protection|polarized\s*uv)\b"
                            if re.search(uv_spec_pat, all_aspect_str):
                                status = "MATCH"
                                evidence_source = "aspects:protective_spec"
                            elif re.search(uv_spec_pat, title):
                                status = "MATCH"
                                evidence_source = "title:stated_protective_claim"
                            elif re.search(uv_spec_pat, desc):
                                status = "MATCH"
                                evidence_source = "description:stated_protective_claim"
                        elif any(t in tokens for t in ("winter", "cold", "snow", "freezing", "warmth", "warm", "insulation", "insulated")):
                            winter_pat = r"\b(?:winter|cold\s+weather|insulated|insulation|thermal|warm|warmth|fleece|shearling|snow|weatherproof|gore[-\s]*tex|all[-\s]*weather|thinsulate|polar\s*fleece)\b"
                            if re.search(winter_pat, all_aspect_str):
                                status = "MATCH"
                                evidence_source = "aspects:winter_suitability"
                            elif re.search(winter_pat, title):
                                status = "MATCH"
                                evidence_source = "title:stated_winter_claim"
                            elif re.search(winter_pat, desc):
                                status = "MATCH"
                                evidence_source = "description:stated_winter_claim"
                        elif any(t in tokens for t in ("comfort", "comfortable", "cushion", "cushioned", "cushioning", "padded")):
                            comfort_pat = r"\b(?:comfort|comfortable|cushion(?:ed|ing)?|boost|cloudfoam|eva|memory\s+foam|padded|padding|soft|orthotic|ergonomic|relaxed\s+fit)\b"
                            if re.search(comfort_pat, all_aspect_str):
                                status = "MATCH"
                                evidence_source = "aspects:comfort_evidence"
                            elif re.search(comfort_pat, title):
                                status = "MATCH"
                                evidence_source = "title:stated_comfort_claim"
                            elif re.search(comfort_pat, desc):
                                status = "MATCH"
                                evidence_source = "description:stated_comfort_claim"
                        elif any(t in tokens for t in ("waterproof", "weatherproof", "rain", "rainproof")):
                            water_pat = r"\b(?:waterproof|water[-\s]*resistant|weatherproof|gore[-\s]*tex|rainproof)\b"
                            if re.search(water_pat, all_aspect_str):
                                status = "MATCH"
                                evidence_source = "aspects:weather_protection"
                            elif re.search(water_pat, title):
                                status = "MATCH"
                                evidence_source = "title:stated_weather_claim"
                            elif re.search(water_pat, desc):
                                status = "MATCH"
                                evidence_source = "description:stated_weather_claim"
                        elif tokens and all(re.search(r"\b" + re.escape(t) + r"\b", all_aspect_str) for t in tokens):
                            status = "MATCH"
                            evidence_source = "aspects:functional_specification"
                        elif tokens and all(re.search(r"\b" + re.escape(t) + r"\b", f"{title} {desc}") for t in tokens):
                            # Stated claim in listing title/description
                            status = "MATCH"
                            evidence_source = "listing_stated_functional_claim"

                item_verdicts[req_id] = {
                    "status": status,
                    "source_item_id": iid,
                    "task_id": task_id,
                    "search_fingerprint": search_fingerprint,
                    "evidence_source": evidence_source or "",
                }
        return verdicts
