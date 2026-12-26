"""Conservative ordering over verified listings and explicit preferences."""
import math
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple


def _price(item):
    money = item.get("price")
    if not isinstance(money, dict) or not isinstance(money.get("currency"), str):
        return None
    try:
        amount = Decimal(str(money.get("value")))
        if not amount.is_finite() or amount < 0:
            return None
    except (InvalidOperation, ValueError, TypeError):
        return None
    return amount, money["currency"].upper()


class ItemRanker:
    """Intelligent multi-criteria ranking over verified listings and explicit preferences."""

    @staticmethod
    def _effective_total_cost(item: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], bool]:
        """Return (listed_price, shipping_cost_if_known, free_shipping_confirmed)."""
        p_info = _price(item)
        listed = float(p_info[0]) if p_info is not None else None
        ship_cost: Optional[float] = None
        free_confirmed = False
        if item.get("free_shipping") is True:
            ship_cost = 0.0
            free_confirmed = True
        else:
            opts = item.get("shippingOptions") or []
            if isinstance(opts, list) and opts and isinstance(opts[0], dict):
                sc = opts[0].get("shippingCost") or {}
                if isinstance(sc, dict) and sc.get("value") is not None:
                    try:
                        val = float(sc["value"])
                        if math.isfinite(val) and val >= 0:
                            ship_cost = val
                            free_confirmed = (val == 0.0)
                    except (TypeError, ValueError):
                        pass
        return listed, ship_cost, free_confirmed

    @classmethod
    def _objective_weights(cls, constraints: Dict[str, Any]) -> Dict[str, float]:
        """Derive dynamic ranking weights from the user's stated shopping objective."""
        pref = str(constraints.get("price_preference") or "").lower()
        sort = str(constraints.get("sort") or "").lower()
        goal_text = " ".join([
            str(constraints.get("search_query") or ""),
            str(constraints.get("use_case") or ""),
            str(constraints.get("purpose") or ""),
            " ".join(str(x) for x in (constraints.get("soft_preferences") or constraints.get("preferences") or [])),
        ]).lower()

        weights = {
            "compatibility": 0.26,
            "preferences": 0.24,
            "evidence": 0.14,
            "cost": 0.14,
            "condition": 0.08,
            "seller": 0.09,
            "delivery_returns": 0.05,
        }
        if pref in {"cheap", "reasonable", "budget"} or sort in {"price", "lowest", "price_asc"}:
            weights["cost"] += 0.14
            weights["preferences"] -= 0.04
            weights["condition"] -= 0.04
            weights["seller"] -= 0.03
            weights["delivery_returns"] += 0.02
            weights["compatibility"] -= 0.05
        if any(w in goal_text for w in ("comfortable", "comfort", "ergonomic", "long hours", "quality", "durable", "heavy duty", "pro", "high performance")):
            weights["preferences"] += 0.08
            weights["compatibility"] += 0.05
            weights["cost"] -= 0.06
            weights["condition"] -= 0.03
            weights["seller"] -= 0.04
        if constraints.get("min_seller_rating") or any(w in goal_text for w in ("better rating", "better review", "trusted seller", "top rated")):
            weights["seller"] += 0.12
            weights["evidence"] += 0.03
            weights["cost"] -= 0.08
            weights["condition"] -= 0.04
            weights["preferences"] -= 0.03
        total_w = sum(weights.values()) or 1.0
        return {k: v / total_w for k, v in weights.items()}

    @classmethod
    def evaluate_ranking_factors(
        cls,
        item: Dict[str, Any],
        constraints: Dict[str, Any],
        *,
        compat: Optional[Dict[str, Any]] = None,
        price_bounds: Tuple[Optional[float], Optional[float]] = (None, None),
    ) -> Dict[str, Any]:
        """Compute separated compatibility, preference, evidence, cost, seller, and transparency signals."""
        constraints = constraints or {}
        query = str(constraints.get("search_query") or constraints.get("query") or "")
        if compat is None:
            from artemis.ai.relevance_validator import ProductRelevanceValidator
            compat = ProductRelevanceValidator.evaluate_compatibility(query, item, constraints=constraints)

        title_low = str(item.get("title") or "").lower()
        desc_low = str(item.get("shortDescription") or item.get("description") or "").lower()
        asp_dict = item.get("aspects") or {}
        loc_aspects = item.get("localizedAspects") or []
        asp_parts = [f"{k} {v}" for k, v in asp_dict.items()] if isinstance(asp_dict, dict) else []
        for entry in loc_aspects:
            if isinstance(entry, dict) and entry.get("name"):
                asp_parts.append(f"{entry['name']} {entry.get('value', '')}")
        item_surface = f"{title_low} {desc_low} {' '.join(asp_parts)}".lower()

        compat_score = float(compat.get("compatibility_score", 0.7))

        af = constraints.get("aspect_filters") or {}
        raw_reqs = constraints.get("raw_aspects") or {}
        soft_prefs = constraints.get("soft_preferences") or constraints.get("preferences") or []
        all_pref_tokens: List[Tuple[str, str]] = []
        for src_map in (af, raw_reqs):
            if isinstance(src_map, dict):
                for k, v in src_map.items():
                    vals = v if isinstance(v, list) else [v]
                    for val in vals:
                        for sub in re.split(r",|;|\s+and\s+|\s+or\s+", str(val)):
                            tok = sub.strip()
                            if len(tok) >= 2:
                                all_pref_tokens.append((str(k), tok))
        for sp in soft_prefs:
            if isinstance(sp, str) and len(sp.strip()) >= 2:
                all_pref_tokens.append(("preference", sp.strip()))

        pref_matches: List[str] = []
        pref_unknowns: List[str] = []
        for lbl, tok in all_pref_tokens:
            tok_low = tok.lower()
            if re.search(r"(?<!\w)" + re.escape(tok_low) + r"(?!\w)", item_surface):
                pref_matches.append(f"{lbl}: {tok}" if lbl != "preference" else tok)
            else:
                pref_unknowns.append(f"{lbl}: {tok}" if lbl != "preference" else tok)
        pref_score = (
            len(pref_matches) / len(all_pref_tokens)
            if all_pref_tokens
            else min(1.0, 0.55 + 0.12 * len(compat.get("verified_signals") or []))
        )

        has_structured_aspects = bool(asp_dict or loc_aspects)
        listed_p, ship_cost, free_ship_confirmed = cls._effective_total_cost(item)
        cond_str = str(item.get("condition") or "").strip()
        cond_known = bool(cond_str and cond_str.lower() not in {"unknown", "none", "null", "n/a", "verified"})
        seller = item.get("seller") if isinstance(item.get("seller"), dict) else {}
        fb_pct = seller.get("feedbackPercentage")
        fb_score = seller.get("feedbackScore")
        ret_terms = item.get("returnTerms") or {}
        returns_known = ("returnsAccepted" in ret_terms) or ("returns_accepted" in item)
        returns_accepted = bool(ret_terms.get("returnsAccepted") or item.get("returns_accepted"))

        ev_points = 0.0
        ev_points += 0.35 if has_structured_aspects else 0.05
        ev_points += 0.20 if (item.get("_evidence_source") in {"hydrated_get_item", "persisted_db"}) else 0.05
        ev_points += 0.15 if cond_known else 0.0
        ev_points += 0.15 if fb_pct is not None else 0.0
        ev_points += 0.15 if (ship_cost is not None or returns_known) else 0.0
        evidence_score = min(1.0, ev_points)

        est_total = (listed_p + (ship_cost or 0.0)) if listed_p is not None else None
        min_p, max_p = price_bounds
        target_price = (
            constraints.get("soft_price_target")
            or constraints.get("price_target")
            or constraints.get("target_price")
        )
        if est_total is None:
            cost_score = 0.25
        elif target_price is not None and float(target_price) > 0:
            target_p = float(target_price)
            sigma = max(10.0, 0.20 * target_p)
            cost_score = math.exp(-0.5 * ((est_total - target_p) / sigma) ** 2)
        elif max_p is not None and min_p is not None and max_p > min_p:
            cost_score = max(0.0, min(1.0, 1.0 - (est_total - min_p) / (max_p - min_p)))
        else:
            budget_max = constraints.get("price_max")
            if budget_max and float(budget_max) > 0:
                cost_score = max(0.1, min(1.0, 1.0 - (est_total / (float(budget_max) * 1.25))))
            else:
                cost_score = 0.6

        cond_req = [str(c).lower() for c in (constraints.get("conditions") or [])]
        cond_low = cond_str.lower()
        if cond_req and cond_known:
            cond_score = 1.0 if any(cr in cond_low or cond_low in cr for cr in cond_req) else 0.45
        elif "new" in cond_low:
            cond_score = 1.0
        elif any(k in cond_low for k in ("open box", "refurbished", "excellent")):
            cond_score = 0.85
        elif any(k in cond_low for k in ("used", "pre-owned", "good", "very good")):
            cond_score = 0.7
        else:
            cond_score = 0.35

        try:
            pct_f = float(fb_pct) if fb_pct is not None else None
        except (TypeError, ValueError):
            pct_f = None
        try:
            cnt_i = int(fb_score) if fb_score is not None else 0
        except (TypeError, ValueError):
            cnt_i = 0
        if pct_f is not None:
            pct_norm = max(0.0, min(1.0, (pct_f - 85.0) / 15.0))
            vol_bonus = min(0.2, math.log10(max(1, cnt_i) + 1) / 20.0) if cnt_i > 0 else 0.0
            seller_score = min(1.0, 0.8 * pct_norm + vol_bonus)
        else:
            seller_score = 0.3

        dr_score = 0.35
        if free_ship_confirmed:
            dr_score += 0.35
        elif ship_cost is not None:
            dr_score += 0.15
        if returns_known and returns_accepted:
            dr_score += 0.30
        elif returns_known and not returns_accepted:
            dr_score -= 0.10
        dr_score = max(0.0, min(1.0, dr_score))

        weights = cls._objective_weights(constraints)
        factor_scores = {
            "compatibility": round(compat_score, 3),
            "preferences": round(pref_score, 3),
            "evidence": round(evidence_score, 3),
            "cost": round(cost_score, 3),
            "condition": round(cond_score, 3),
            "seller": round(seller_score, 3),
            "delivery_returns": round(dr_score, 3),
        }
        weighted = sum(factor_scores[k] * weights.get(k, 0.0) for k in factor_scores) * 100.0

        why_ranked: List[str] = []
        if query and compat.get("verdict") in ("COMPATIBLE", "ELIGIBLE"):
            why_ranked.append("Matches requested product subtype and intended use")
        elif query and compat.get("verdict") == "UNCERTAIN":
            why_ranked.append("Intended-use compatibility unconfirmed")
        if pref_matches:
            why_ranked.append("Verified: " + ", ".join(pref_matches[:4]))
        if free_ship_confirmed:
            why_ranked.append("Confirmed free shipping")
        elif ship_cost is not None:
            why_ranked.append(f"Confirmed ${ship_cost:.2f} shipping")
        if pct_f is not None and pct_f >= 97.0:
            why_ranked.append(f"High seller rating ({pct_f:.1f}%)")
        if returns_known and returns_accepted:
            why_ranked.append("Returns accepted")

        unknown_attrs = list(dict.fromkeys([*pref_unknowns, *(compat.get("missing_signals") or [])]))
        if ship_cost is None and not free_ship_confirmed:
            unknown_attrs.append("shipping_cost")
        if not returns_known:
            unknown_attrs.append("return_policy")

        return {
            "compatibility_verdict": compat.get("verdict", "UNCERTAIN"),
            "category_alignment": compat.get("category_alignment"),
            "verified_signals": compat.get("verified_signals", []),
            "preference_matches": pref_matches,
            "unknown_attributes": unknown_attrs,
            "evidence_confidence": round(evidence_score, 3),
            "factor_scores": factor_scores,
            "weights": {k: round(v, 3) for k, v in weights.items()},
            "composite_score": round(weighted, 2),
            "total_cost_info": {
                "listed_price": listed_p,
                "shipping_cost": ship_cost,
                "shipping_known": ship_cost is not None,
                "free_shipping_confirmed": free_ship_confirmed,
                "estimated_total": round(est_total, 2) if est_total is not None else None,
                "checkout_total_status": "unverified_until_checkout",
            },
            "why_ranked": why_ranked,
        }

    @classmethod
    def calculate_score(cls, item, constraints):
        factors = cls.evaluate_ranking_factors(item, constraints or {})
        return float(factors["composite_score"])

    @classmethod
    def rank_items(cls, items, constraints):
        """
        Universal Rule: Product relevance validation MUST happen BEFORE recommendation ranking.
        Hard requirement violations and cross-category/accessory conflicts are purged prior to scoring.
        """
        if not items:
            return []
        constraints = constraints or {}
        # Never allow failed hard-requirement items back into ranking regardless of score/cost
        items = [it for it in items if (it.get("validation") or {}).get("status") != "fail"]
        if not items:
            return []
        query = str(constraints.get("search_query") or constraints.get("query") or "")
        if query or constraints.get("aspect_filters"):
            from artemis.ai.relevance_validator import ProductRelevanceValidator
            valid_items, rejected_entries = ProductRelevanceValidator.filter_relevant_items(
                query, list(items), constraints=constraints
            )
            if valid_items:
                items = valid_items
            elif rejected_entries:
                # Purge any item rejected for explicit negative conflict, material conflict, or strict identity mismatch
                hard_rejected_ids = {
                    id(r["item"])
                    for r in rejected_entries
                    if any(
                        kw in str(r.get("reason", "")).lower()
                        for kw in (
                            "negative conflict",
                            "matched negative conflict",
                            "subtype conflict",
                            "subtype/intended-use conflict",
                            "compatibility",
                            "material",
                            "accessory",
                            "required product identity",
                            "essential category terms",
                            "completely different category",
                            "below requested",
                            "below threshold",
                            "condition id",
                            "model mismatch",
                            "specification mismatch",
                            "does not match requested",
                        )
                    )
                }
                if hard_rejected_ids:
                    items = [it for it in items if id(it) not in hard_rejected_ids]

        has_ast = isinstance(constraints.get("filter_ast"), dict)
        if has_ast:
            from backend.filters.filter_ast import ast_from_dict
            from artemis.ebay.eligibility_gate import EligibilityGate

            ast_obj = ast_from_dict(constraints["filter_ast"])
            gate_res = EligibilityGate().evaluate(list(items), ast_obj)
            eligible_items = []
            for ie in gate_res.eligible:
                ie.item["_ast_eligibility"] = "eligible"
                eligible_items.append(ie.item)
            needs_ver_items = []
            for ie in gate_res.needs_verification:
                ie.item["_ast_eligibility"] = "needs_verification"
                needs_ver_items.append(ie.item)
            for ie in gate_res.ineligible:
                ie.item["_ast_eligibility"] = "ineligible"
            items = eligible_items + needs_ver_items

        result = list(items)
        from artemis.ai.relevance_validator import ProductRelevanceValidator
        est_totals = [
            (cls._effective_total_cost(it)[0] or 0.0) + (cls._effective_total_cost(it)[1] or 0.0)
            for it in result
            if cls._effective_total_cost(it)[0] is not None
        ]
        price_bounds = (min(est_totals), max(est_totals)) if len(est_totals) >= 2 else (None, None)

        for item in result:
            compat = ((item.get("validation") or {}).get("scorecard") or {}).get("compatibility")
            if not isinstance(compat, dict):
                compat = ProductRelevanceValidator.evaluate_compatibility(query, item, constraints=constraints)
            factors = cls.evaluate_ranking_factors(item, constraints, compat=compat, price_bounds=price_bounds)
            item["composite_score"] = factors["composite_score"]
            item["ranking_breakdown"] = factors
            item["ranking_reasons"] = list(factors["why_ranked"])
            # Strictly separate verified (tier 0) from unconfirmed / uncertain (tier 1)
            val_status = str((item.get("validation") or {}).get("status") or "")
            ast_status = item.get("_ast_eligibility")
            if ast_status == "needs_verification" or val_status == "unknown" or compat.get("verdict") == "UNCERTAIN":
                item["_eligibility_tier"] = 1
                item["_ast_eligibility"] = ast_status or "needs_verification"
            else:
                item["_eligibility_tier"] = 0
                item["_ast_eligibility"] = ast_status or "eligible"

        tier_rank = {"eligible": 0, "needs_verification": 1}
        sort = str(constraints.get("sort") or "").casefold()
        direction = "asc" if sort in {"price", "lowest", "price_asc"} else "desc" if sort in {"-price", "highest", "price_desc"} else None
        if direction is None and not sort and constraints.get("price_preference") in {"cheap", "reasonable"}:
            direction = "asc"
        prices = [_price(item) for item in result]
        currencies = {price[1] for price in prices if price is not None}
        if direction and len(currencies) == 1:
            # Unknown prices always follow known prices; confirmed eligible strictly precede needs_verification.
            known = [item for item in result if _price(item) is not None]
            unknown = [item for item in result if _price(item) is None]
            known.sort(
                key=lambda item: (
                    _price(item)[0] if direction == "asc" else -_price(item)[0],
                    -float(item.get("composite_score") or 0.0),
                )
            )
            known.sort(key=lambda item: item.get("_eligibility_tier", tier_rank.get(item.get("_ast_eligibility"), 1)))
            unknown.sort(key=lambda item: item.get("_eligibility_tier", tier_rank.get(item.get("_ast_eligibility"), 1)))
            for item in known:
                dir_tag = "item_price_ascending" if direction == "asc" else "item_price_descending"
                if dir_tag not in item["ranking_reasons"]:
                    item["ranking_reasons"].insert(0, dir_tag)
            combined = known + unknown
            return (
                [item for item in combined if item.get("_eligibility_tier", 1) == 0]
                + [item for item in combined if item.get("_eligibility_tier", 1) != 0]
            )

        # Always keep verified tier (0) strictly ahead of unconfirmed tier (1), then order by objective-adaptive score.
        # When currencies are mixed or sorting by price is ambiguous, preserve relative input order instead of
        # computing invalid cross-currency comparisons.
        if sort in {"price", "lowest", "price_asc", "-price", "highest", "price_desc"} and len(currencies) > 1:
            return list(result)

        result.sort(
            key=lambda it: (
                it.get("_eligibility_tier", 1),
                -float(it.get("composite_score") or 0.0),
            )
        )

        return result

    @classmethod
    def build_fact_bundle(cls, items, constraints):
        """Constructs a deterministic fact bundle for the conversational advisor."""
        ranked = cls.rank_items(items, constraints)
        top = ranked[0] if ranked else None
        runner = ranked[1] if len(ranked) > 1 else None

        top_meta = None
        if top:
            p_info = _price(top)
            top_meta = {
                "itemId": top.get("itemId"),
                "title": top.get("title"),
                "price": float(p_info[0]) if p_info else None,
                "currency": p_info[1] if p_info else "USD",
                "seller_score": (top.get("seller") or {}).get("feedbackPercentage"),
                "condition": top.get("condition"),
            }

        runner_meta = None
        if runner:
            p_info = _price(runner)
            runner_meta = {
                "itemId": runner.get("itemId"),
                "title": runner.get("title"),
                "price": float(p_info[0]) if p_info else None,
                "currency": p_info[1] if p_info else "USD",
                "seller_score": (runner.get("seller") or {}).get("feedbackPercentage"),
                "condition": runner.get("condition"),
            }

        return {
            "top_pick": top_meta,
            "value_pick": runner_meta,
            "total_items": len(items),
            "ranked_items": ranked,
            "hard_constraints_passed": list((constraints.get("aspect_filters") or {}).keys()),
            "active_sort": constraints.get("sort") or constraints.get("price_preference"),
        }
