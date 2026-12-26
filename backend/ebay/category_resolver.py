import re
from typing import Any, Dict, List, Optional, Set, Tuple
from artemis.core.logger import get_logger
from backend.ebay.taxonomy_client import TaxonomyClient

try:
    from backend.domain.contracts import (
        CanonicalProductIdentity,
        CanonicalCategory,
        CategoryCandidate,
        DiscoverySnapshot,
    )
except ImportError:
    CanonicalProductIdentity = None
    CanonicalCategory = None
    CategoryCandidate = None
    DiscoverySnapshot = None

logger = get_logger("category_resolver")

HEURISTIC_MAP = []  # Deprecated compatibility export; no product catalog seeds.

# Compatibility export for callers migrating from the retired category rules.
PRIORITY_GUARDS = []  # Deprecated compatibility export; use live taxonomy.

# Compatibility export for callers migrating from the retired category rules.
HEURISTIC_OVERRIDES = []  # Deprecated compatibility export; use live taxonomy.


# Compatibility export; ambiguity is resolved from user context and live taxonomy.
AMBIGUOUS_PRODUCT_INTENTS = {}


class CategoryResolver:
    """Resolves natural language queries into verified eBay leaf category IDs with semantic hierarchy verification."""

    @classmethod
    def extract_category_search_phrase(cls, query: str) -> str:
        """
        Extracts product entity + category-defining modifiers from a query,
        stripping specifications, price/budget constraints, and toggles.
        """
        q = str(query or "").strip()
        if not q:
            return ""
        # Normalize comma-grouped numbers first (e.g. "$1,500" -> "$1500")
        q = re.sub(r"(?<=\d),(?=\d{3}\b)", "", q)

        # Strip conversational filler prefixes in longest-first order
        q = re.sub(
            r"^(?:(?:what|how)\s+about\s+(?:an?|the)?\s*|(?:actually|now|also|instead|please|okay|ok|then|next)[,\s]+)*",
            "",
            q,
            flags=re.I,
        )
        # Normalize contractions before the anchored prefix grammar. Without this,
        # "I'm looking for a good Wi-Fi router" left the whole preamble in the product
        # identity because the old pattern only recognised "I am looking for".
        q = re.sub(
            r"^(?:i\s*['\u2019]?\s*m|i\s+am|we\s*['\u2019]?\s*re|we\s+are)\s+"
            r"(?:(?:also\s+)?(?:looking|searching)\s+(?:for|to\s+(?:buy|find|get|purchase))\s+|"
            r"(?:in\s+the\s+market|on\s+the\s+lookout)\s+for\s+|after\s+)",
            "",
            q,
            flags=re.I,
        )
        q = re.sub(
            r"^(?:(?:can|could|would)\s+you\s+(?:please\s+)?)?"
            r"(?:(?:i\s*(?:also\s+)?(?:want|need|would\s+like|'d\s+like|am\s+looking\s+for|meant)\s*"
            r"(?:to\s+(?:buy|find|look\s+for|search\s+for|get|purchase|say)\s+)?)|"
            r"(?:(?:search|look(?:ing)?)\s+for\s+)|"
            r"(?:(?:find|search|get|show|switch\s+to|move\s+to|change\s+to|recommend|suggest|buy|purchase)(?:\s+me)?\s+))"
            r"(?:(?:another|other)\s+)?(?:(?:an|a|some|the)\b\s+)?",
            "",
            q,
            flags=re.I,
        )

        # Strip price/budget constraints and range expressions with universal currency symbols & names
        q = re.sub(
            r"\b(?:between|from)\s*[$£€¥₹₩₽₪₫]?\s*\d+(?:\.\d+)?\s*(?:usd|gbp|eur|cad|aud|inr|jpy|cny|pkr|dollars?|bucks?|pounds?|quid|euros?|rupees?|yen|won)?\s*(?:and|to|-)\s*[$£€¥₹₩₽₪₫]?\s*\d+(?:\.\d+)?(?:\s*(?:usd|gbp|eur|cad|aud|inr|jpy|cny|pkr|dollars?|bucks?|pounds?|quid|euros?|rupees?|yen|won))?\b",
            "",
            q,
            flags=re.I,
        )
        q = re.sub(
            r"\b(?:under|below|less\s*than|at\s*most|around|about|approx(?:\.|imately)?|up\s*to|no\s+more\s+than|max(?:imum)?(?:\s+(?:budget|price))?(?:\s+(?:of|is))?|over|above|at\s*least|more\s*than|within)\s*[$£€¥₹₩₽₪₫]?\s*\d+(?:\.\d+)?(?:\s*(?:usd|gbp|eur|cad|aud|inr|jpy|cny|pkr|dollars?|bucks?|pounds?|quid|euros?|rupees?|yen|won|cents?|pence))?\b",
            "",
            q,
            flags=re.I,
        )
        q = re.sub(r"[$£€¥₹₩₽₪₫]\s*\d+(?:\.\d+)?\b|\b\d+(?:\.\d+)?\s*(?:[$£€¥₹₩₽₪₫]|usd|gbp|eur|cad|aud|inr|jpy|cny|pkr|dollars?|bucks?|pounds?|quid|euros?|rupees?|yen|won)\b", "", q, flags=re.I)
        q = re.sub(r"\b(?:usd|gbp|eur|cad|aud|inr|jpy|cny|pkr|dollars?|bucks?|pounds?|quid|euros?|rupees?|yen|won|cents?|pence)\b", "", q, flags=re.I)
        q = re.sub(r"\b(?:cheap|expensive|affordable|budget|low\s*price)\b", "", q, flags=re.I)

        # Strip buying format and shipping toggles
        q = re.sub(r"\b(?:free\s*(?:shipping|delivery|returns?)|returns?\s*accepted|buy\s*it\s*now|auction)\b", "", q, flags=re.I)

        # Strip negative/exclusion clauses before condition terms
        q = re.sub(
            r"\b(?:and\s+)?(?:not|except|exclude|excluding|without|avoid|no)\s+[a-zA-Z0-9\-\s]+?(?=(?:\s+(?:and|or|with|for)\b|[,.;!?]|$))",
            "",
            q,
            flags=re.I,
        )

        # Strip condition terms
        q = re.sub(r"\b(?:only\s+new|brand\s*new|sealed|unopened|certified\s*refurbished|refurbished|like\s*new|pre[-\s]*owned|used|damaged)\b", "", q, flags=re.I)

        # Strip numeric quantities with units and sizing specifications; retain all product and model terms across all domains.
        q = re.sub(r"\b(?:in\s+)?size\s+[a-z0-9\.\/\-]+\b", "", q, flags=re.I)
        q = re.sub(r"\b\d+(?:\.\d+)?\s*(?:gb|tb|mb|kb|hz|khz|mhz|ghz|w|watt|watts|kw|v|volt|volts|mah|ah|amp|amps|in(?:ch(?:es)?)?|cm|mm|m|ft|feet|yd|yards|oz|lbs?|kg|g|mg|l|liters?|litres?|ml|gal|gallons?|tons?|btu(?:/h)?|hp|cc|gpm|rpm|cfm|psi|bar|kpa|fps|dpi)\b(?:\s*(?:ram|memory|ssd|hdd|storage|refresh\s*rate|screen|capacity|engine|flow\s*rate|speed|pressure))?", "", q, flags=re.I)
        q = re.sub(r"\b(?:flow\s*rate|flowrate)\b", "", q, flags=re.I)

        # Strip corporate noise suffixes (e.g. "company", "co", "inc", "corp", "official store")
        q = re.sub(
            r"\b(?:company|co\.?|inc\.?|corp\.?|corporation|ltd\.?|limited|official\s+store)\b",
            "",
            q,
            flags=re.I,
        )

        # AC is ambiguous: do not corrupt "AC adapter", "AC/DC", or auto parts.
        hvac_context = bool(re.search(
            r"\b(?:air\s+condition(?:er|ing)|mini\s*split|room\s*cooling|\d+(?:\.\d+)?\s*(?:tons?|btu(?:/h)?))\b",
            q, flags=re.I,
        ))
        other_ac_context = bool(re.search(
            r"\b(?:ac\s*(?:/|and)\s*dc|ac\s+(?:adapter|compressor|charger)|automotive|vehicle)\b",
            q, flags=re.I,
        ))
        if hvac_context and not other_ac_context:
            q = re.sub(r"\bAC\b", "air conditioner", q, flags=re.I)

        # Strip relative clauses expressing conditions, preferences, or environments (universal grammar)
        # e.g. "that are comfortable in winter", "which is suitable for coding", "that are durable"
        q = re.sub(
            r"\b(?:that|which|who)\s+(?:are|is|were|was|can|will|should|must)\b.*$",
            "",
            q,
            flags=re.I,
        )
        # Strip temporal / environmental / conditional prepositional adjuncts: 'in ...', 'during ...'
        # (excluding compound terms like 'all in one')
        q = re.sub(
            r"(?<!\ball)\s+\b(?:in|during)\s+.*$",
            "",
            q,
            flags=re.I,
        )

        # Strip trailing filler tokens, prepositions, and connector words left dangling after stripping constraints
        q = re.sub(r"\b(?:under|below|less\s*than|at\s*most|around|about|over|above|at\s*least|within|with|too|please|for|at|in|to)\b\s*$", "", q, flags=re.I)
        q = re.sub(r"\bwith\b\s+(?=(?:for|under|below|at|$))", "", q, flags=re.I)
        # Strip a leading article / generic quality adjective left after conversational prefixes.
        q = re.sub(
            r"^(?:(?:a|an|some|the|good|great|nice|best|quality|decent|reliable)\s+)+",
            "",
            q,
            flags=re.I,
        )

        # Clean punctuation (preserve apostrophe for possessives like men's) and collapse spaces
        q = re.sub(r"[^\w\s\-\&']", " ", q)
        q = re.sub(r"\s+", " ", q).strip()
        q = re.sub(r"^(?:with|and|or)\s+|\s+(?:with|and|or|under|below|for|at|in|to)$", "", q, flags=re.I).strip()

        # Strip leading pronoun reference (e.g. "it for my university work")
        q = re.sub(r"^(?:it|this|that|them|these|those)\s+(?:is\s+)?(?:for\s+)?", "", q, flags=re.I).strip()
        # If the phrase is purely an intended use / workload context without a product noun, return empty string
        if re.match(r"^(?:(?:my\s+)?(?:university|college|school|office)\s+work|study|gaming|coding|programming|workload)$", q, flags=re.I):
            return ""

        return q

    @staticmethod
    def _candidate_tokens(candidate: dict) -> Tuple[set, set, list]:
        name = str(candidate.get("categoryName") or candidate.get("name") or "")
        ancestors = candidate.get("ancestors") or candidate.get("categoryTreeNodeAncestors") or []
        ancestor_names = [str(a.get("categoryName") or "") for a in ancestors if isinstance(a, dict) and a.get("categoryName")]
        path_list = candidate.get("path") or (ancestor_names + ([name] if name else []))
        leaf_tokens = {w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) >= 2}
        ancestor_tokens = {
            w for part in ancestor_names for w in re.findall(r"[a-z0-9]+", part.lower()) if len(w) >= 2
        }
        return leaf_tokens, ancestor_tokens, list(path_list)

    @staticmethod
    def _stem_word(word: str) -> str:
        try:
            from backend.conversation.semantic_arbiter import stem_morphological_token
            return stem_morphological_token(word)
        except ImportError:
            w = word.lower()
            if len(w) > 4 and w.endswith("ies"):
                return w[:-3] + "y"
            if len(w) > 3 and w.endswith("es") and not w.endswith(("ses", "xes", "zes", "ches", "shes")):
                return w[:-1]
            if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
                return w[:-1]
            return w

    @classmethod
    def evaluate_category_candidates(
        cls,
        candidates: list,
        query: str = "",
        intended_use: str = "",
        subtype: str = "",
        product_identity: str = "",
        requirements: Optional[list] = None,
        canonical_identity: Optional[Any] = None,
    ) -> dict:
        """
        Evaluate eBay Taxonomy candidate leaf categories + ancestors against user product
        identity, intended use, subtype, and requirements without hardcoded categories/IDs.
        """
        valid = [c for c in (candidates or []) if isinstance(c, dict) and str(c.get("categoryId") or c.get("id") or "").isdigit()]
        if not valid:
            return {
                "selected": None,
                "selection_status": "UNAVAILABLE",
                "clarification_needed": False,
                "confidence_tier": "LOW",
                "confidence_score": 0.0,
                "ambiguous_candidates": [],
                "scored_candidates": [],
            }

        STOPWORDS = {
            "the", "and", "for", "with", "from", "that", "this", "into", "your", "new",
            "other", "all", "item", "items", "type", "more", "find", "need", "want", "looking",
        }

        q_text = str(query or "").strip()
        prod_text = str(product_identity or cls.extract_category_search_phrase(q_text) or q_text).strip()
        intent_raw = " ".join(p for p in (intended_use, subtype) if p).strip()
        # Extract any "for <intended use>" tail from query if intended_use wasn't passed explicitly
        m_for = re.search(r"\bfor\s+([a-z0-9\s\-]{3,60})$", q_text, re.I)
        if m_for and not intent_raw:
            intent_raw = m_for.group(1).strip()

        def _extract_stems(text: str) -> set:
            return {
                cls._stem_word(w)
                for w in re.findall(r"[a-z0-9]+", str(text or "").lower())
                if len(w) >= 2 and w not in STOPWORDS
            }

        query_stems = _extract_stems(q_text)
        prod_stems = _extract_stems(prod_text)
        intent_stems = _extract_stems(intent_raw)
        all_req_values = []
        for r in (requirements or []):
            if isinstance(r, dict) and r.get("value") is not None:
                v = r["value"]
                all_req_values.extend(v if isinstance(v, list) else [v])
        req_stems = _extract_stems(" ".join(str(x) for x in all_req_values))
        combined_user_stems = query_stems | prod_stems | intent_stems | req_stems

        # Does user want an accessory/part themselves? Look at head phrase before "for ..."
        head_phrase = re.split(r"\bfor\b|\bwith\b", (product_identity or prod_text or q_text).lower(), maxsplit=1)[0]
        head_words = [w for w in re.findall(r"[a-z0-9]+", head_phrase) if w not in STOPWORDS]
        head_stems = {cls._stem_word(w) for w in head_words}
        user_wants_accessory = any(cls._stem_word(w) in {"accessori", "part", "attach", "replac"} for w in head_words)

        # Modifier / intended-use stems excluding the bare product head noun
        if len(head_words) > 1:
            modifier_stems = intent_stems | req_stems | {cls._stem_word(w) for w in head_words[:-1]}
        else:
            modifier_stems = intent_stems | (query_stems - head_stems)

        head_noun = cls._stem_word(head_words[-1]) if head_words else ""
        if canonical_identity is not None:
            if hasattr(canonical_identity, "head_noun") and canonical_identity.head_noun:
                head_noun = cls._stem_word(canonical_identity.head_noun)
            elif isinstance(canonical_identity, dict) and canonical_identity.get("head_noun"):
                head_noun = cls._stem_word(canonical_identity["head_noun"])

        # Dynamic Head Noun Anchor: check which candidates match the product head noun
        candidates_matching_head = []
        if head_noun:
            for cand in valid:
                l_toks, a_toks, _ = cls._candidate_tokens(cand)
                l_stems = {cls._stem_word(w) for w in l_toks if w not in STOPWORDS}
                a_stems = {cls._stem_word(w) for w in a_toks if w not in STOPWORDS}
                if head_noun in l_stems or head_noun in a_stems:
                    candidates_matching_head.append(cand)

        scored = []
        for idx, cand in enumerate(valid):
            leaf_tokens, anc_tokens, path_list = cls._candidate_tokens(cand)
            leaf_stems = {cls._stem_word(w) for w in leaf_tokens if w not in STOPWORDS}
            anc_stems = {cls._stem_word(w) for w in anc_tokens if w not in STOPWORDS}
            path_stems = leaf_stems | anc_stems

            # Preserve eBay rank order as a meaningful prior signal
            rank_prior = max(0.0, 0.45 - 0.08 * idx)

            # Lexical alignment across category name & ancestors
            leaf_overlap = len(leaf_stems & combined_user_stems)
            anc_overlap = len((anc_stems - leaf_stems) & combined_user_stems)
            intent_leaf_overlap = len(leaf_stems & (intent_stems | req_stems))
            intent_anc_overlap = len(anc_stems & (intent_stems | req_stems))

            # Dynamic semantic path coverage across candidate taxonomy breadcrumb
            query_cov = len(path_stems & query_stems) / max(1, len(query_stems))
            cov_boost = 1.5 if query_cov >= 1.0 else (0.8 if query_cov >= 0.5 else 0.0)

            score = rank_prior + (0.85 * leaf_overlap) + (0.45 * anc_overlap) + (0.65 * intent_leaf_overlap) + (0.35 * intent_anc_overlap) + cov_boost

            # Dynamic Head Noun Preservation & Anti-Hijack Rule:
            # If candidates exist that represent the actual product head noun, candidates that
            # completely lack the product head noun are matching only an attribute or modifier.
            if head_noun and candidates_matching_head:
                if head_noun in leaf_stems:
                    score += 2.0
                elif head_noun in anc_stems:
                    score += 1.2
                else:
                    score -= 3.5

            # Check whether candidate leaf itself (not shared root ancestor like "Cell Phones & Accessories")
            # is an accessory/part category vs main product category via eBay structural branch markers
            leaf_name_lower = str(cand.get("categoryName") or cand.get("name") or "").lower()
            leaf_words_all = [cls._stem_word(w) for w in re.findall(r"[a-z0-9]+", leaf_name_lower) if w not in STOPWORDS]
            leaf_head_noun = leaf_words_all[-1] if leaf_words_all else ""
            leaf_is_primary_target = bool(head_noun and leaf_head_noun and (head_noun == leaf_head_noun or head_noun in leaf_words_all[-2:]))

            is_acc_noun = bool(re.search(
                r"\b(?:accessories|accessory|parts|attachments|replacements?|cases?|covers?|chargers?|adapters?|cables?|batteries|docking\s+stations?|sleeves?|skins?|mounts?|straps?)\b",
                leaf_name_lower
            ))
            non_root_ancestors = [
                str(a.get("categoryName") or "").lower()
                for a in (cand.get("ancestors") or cand.get("categoryTreeNodeAncestors") or [])[1:]
                if isinstance(a, dict)
            ]
            deep_accessory_subtree = any(
                ("accessories" in anc or "attachments" in anc or "replacement parts" in anc or "replacement" in anc or "components & parts" in anc or "components and parts" in anc)
                for anc in non_root_ancestors
            )
            # Distinctive accessory terms (excluding the main product head noun and ancestors)
            distinctive_accessory_stems = leaf_stems - {head_noun} - anc_stems
            user_matches_accessory_leaf = bool(distinctive_accessory_stems & query_stems) and (deep_accessory_subtree or is_acc_noun)
            candidate_is_accessory = False
            if (user_wants_accessory or user_matches_accessory_leaf):
                if is_acc_noun or deep_accessory_subtree:
                    score += 1.5
            else:
                if (is_acc_noun and not leaf_is_primary_target) or (deep_accessory_subtree and not leaf_is_primary_target):
                    candidate_is_accessory = True
                    score -= 3.0

            # Era / decade leaf under Collectibles penalty when user query targets a concrete functional product
            leaf_name_clean = str(cand.get("categoryName") or cand.get("name") or "").lower().strip()
            is_era_leaf = bool(re.match(r"^(?:19\d{2}|20\d{2}|\d{2})s?$", leaf_name_clean) or leaf_name_clean in {"retro", "vintage", "other collectibles", "mid-century modern"})
            all_ancestor_names = [
                str(a.get("categoryName") or "").lower()
                for a in (cand.get("ancestors") or cand.get("categoryTreeNodeAncestors") or [])
                if isinstance(a, dict)
            ]
            is_collectibles_tree = any("collectibles" in anc for anc in all_ancestor_names)
            user_has_collectible_intent = any(w in {"collectible", "collectibles", "memorabilia", "ephemera"} for w in head_words)
            if is_era_leaf and is_collectibles_tree and not user_has_collectible_intent:
                score -= 10.0

            # Deprioritize generic residual "Other ..." leaf when specific functional categories exist
            if leaf_name_clean.startswith("other "):
                score -= 0.5

            # Dynamic Taxonomy Domain Alignment (Category-Agnostic)
            STYLE_ERA_TOKENS = {"vintage", "retro", "century", "mid", "decade", "modern", "antique", "era", "classic", "old"}
            dynamic_anc_domain_match = (anc_stems & (intent_stems | modifier_stems)) - STOPWORDS - {cls._stem_word(w) for w in STYLE_ERA_TOKENS}
            if dynamic_anc_domain_match:
                score += 1.5 * min(3, len(dynamic_anc_domain_match))

            entry = dict(cand)
            entry["_score"] = round(score, 4)
            entry["_rank_index"] = idx
            entry["_leaf_stems"] = sorted(leaf_stems)
            entry["_path_stems"] = sorted(path_stems)
            entry["_is_accessory"] = bool(candidate_is_accessory or deep_accessory_subtree)
            scored.append(entry)

        scored.sort(key=lambda c: (-c["_score"], c["_rank_index"]))
        best = scored[0]
        second = scored[1] if len(scored) > 1 else None

        # Decide status cleanly without forcing opaque/unrelated fixtures into AMBIGUOUS
        has_explicit_disambiguator = bool(intent_stems or subtype or req_stems or modifier_stems)
        best_shared_query = bool(set(best["_path_stems"]) & (prod_stems | query_stems))

        ambiguous_candidates = []
        if second is not None:
            margin = best["_score"] - second["_score"]
            second_shared = bool(set(second["_path_stems"]) & (prod_stems | query_stems))
            both_primary = (not best["_is_accessory"]) and (not second["_is_accessory"])
            diff_leaf = str(best.get("categoryId") or best.get("id")) != str(second.get("categoryId") or second.get("id"))
            distinct_specializations = set(best["_leaf_stems"]) != set(second["_leaf_stems"])
            best_leaf_has_head = bool(set(best["_leaf_stems"]) & {cls._stem_word(w) for w in head_words})
            second_leaf_has_head = bool(set(second["_leaf_stems"]) & {cls._stem_word(w) for w in head_words})

            if (
                not has_explicit_disambiguator
                and both_primary
                and diff_leaf
                and distinct_specializations
                and best_shared_query
                and second_shared
                and margin < 0.55
                and not (best_leaf_has_head and not second_leaf_has_head)
            ):
                ambiguous_candidates = [c for c in scored[:3] if not c["_is_accessory"] and (best["_score"] - c["_score"]) < 0.75]

        if len(ambiguous_candidates) >= 2:
            selection_status = "AMBIGUOUS"
            clarification_needed = True
            confidence_tier = "MEDIUM"
            confidence_score = 0.65
        elif (has_explicit_disambiguator and (best["_rank_index"] > 0 or len(set(best["_path_stems"]) & (intent_stems | req_stems | modifier_stems)) > 0)
              and (second is None or (best["_score"] - second["_score"]) >= 0.65)):
            selection_status = "INTENT_MATCHED"
            clarification_needed = False
            confidence_tier = "HIGH"
            confidence_score = 0.95
        elif best["_score"] < 0.50:
            selection_status = "UNAVAILABLE"
            clarification_needed = True
            confidence_tier = "LOW"
            confidence_score = max(0.0, round(best["_score"] / 2.0, 2))
        else:
            selection_status = "SUGGESTED"
            clarification_needed = False
            if second is not None and (best["_score"] - second["_score"] < 0.40):
                confidence_tier = "MEDIUM"
                confidence_score = 0.70
            else:
                confidence_tier = "HIGH"
                confidence_score = 0.88

        # Clean internal helper keys from returned public candidate structures
        clean_scored = []
        for c in scored:
            clean_c = {k: v for k, v in c.items() if not k.startswith("_")}
            clean_c["relevance_score"] = c["_score"]
            clean_scored.append(clean_c)

        return {
            "selected": clean_scored[0],
            "selection_status": selection_status,
            "clarification_needed": clarification_needed,
            "confidence_tier": confidence_tier,
            "confidence_score": confidence_score,
            "ambiguous_candidates": [{k: v for k, v in c.items() if not k.startswith("_")} for c in ambiguous_candidates],
            "scored_candidates": clean_scored,
        }

    @classmethod
    def resolve_category_with_evaluation_sync(
        cls,
        query: str,
        intended_use: str = "",
        subtype: str = "",
        canonical_identity: Optional[Any] = None,
    ) -> dict:
        """Resolve from live/cached eBay taxonomy with full candidate evaluation and scoring details."""
        q_lower = str(query or "").lower().strip()
        q_clean = cls.extract_category_search_phrase(q_lower).lower()

        base_noun = re.sub(r"\b(?:for|about|with)\s+.*$", "", q_clean).strip()
        words = base_noun.split()
        cand_phrases = [q_clean, base_noun]
        try:
            from backend.conversation.semantic_arbiter import extract_functional_intent
            func_i = extract_functional_intent(query)
            if func_i and func_i.search_keywords:
                cand_phrases.insert(0, func_i.search_keywords)
        except Exception:
            pass
        if len(words) >= 2:
            cand_phrases.append(" ".join(words[-2:]))
        if words:
            cand_phrases.append(words[-1])
        cand_phrases.append(q_lower)

        seen = set()
        search_queries = []
        for c in cand_phrases:
            c_norm = c.strip()
            if c_norm and c_norm not in seen:
                seen.add(c_norm)
                search_queries.append(c_norm)

        for sq in search_queries:
            try:
                suggestions = TaxonomyClient.get_category_suggestions_sync(sq, include_offline_fallback=True)
                if suggestions:
                    eval_res = cls.evaluate_category_candidates(
                        suggestions,
                        query=query,
                        intended_use=intended_use,
                        subtype=subtype,
                        canonical_identity=canonical_identity,
                    )
                    top = eval_res.get("selected")
                    cat_id = str(top.get("categoryId")) if top and top.get("categoryId") else None
                    cat_name = str(top.get("categoryName")) if top and top.get("categoryName") else None
                    status = "Ambiguous" if eval_res["selection_status"] == "AMBIGUOUS" else ("Taxonomy" if top else "Unavailable")

                    snapshot = None
                    if DiscoverySnapshot is not None and CanonicalProductIdentity is not None:
                        try:
                            head_w = words[-1] if words else ""
                            if canonical_identity and hasattr(canonical_identity, "head_noun"):
                                head_w = canonical_identity.head_noun or head_w
                            snapshot = DiscoverySnapshot(
                                product_identity=CanonicalProductIdentity(
                                    name=q_clean,
                                    head_noun=head_w,
                                ),
                                resolved_category_id=cat_id if eval_res["selection_status"] != "AMBIGUOUS" else None,
                                resolved_category_name=cat_name if eval_res["selection_status"] != "AMBIGUOUS" else None,
                                confidence_tier=eval_res.get("confidence_tier", "HIGH"),
                                confidence_score=eval_res.get("confidence_score", 1.0),
                                taxonomy_aspects=(),
                                candidates=tuple(
                                    CategoryCandidate(
                                        category_id=str(c.get("categoryId") or c.get("id")),
                                        category_name=str(c.get("categoryName") or c.get("name")),
                                        path=tuple(c.get("path") or []),
                                        score=float(c.get("relevance_score", 0.0)),
                                        confidence_tier=eval_res.get("confidence_tier", "HIGH"),
                                        is_leaf=True,
                                        selection_status=eval_res["selection_status"],
                                    )
                                    for c in (eval_res.get("scored_candidates") or [])[:5]
                                    if CategoryCandidate is not None
                                ),
                                selection_status=eval_res["selection_status"],
                                clarification_needed=eval_res.get("clarification_needed", False),
                                source="EBAY_TAXONOMY",
                            )
                        except Exception as snap_err:
                            logger.debug(f"DiscoverySnapshot build notice: {snap_err}")

                    return {
                        "category_id": cat_id,
                        "category_name": cat_name,
                        "status": status,
                        "selection_status": eval_res["selection_status"],
                        "clarification_needed": eval_res.get("clarification_needed", False),
                        "confidence_tier": eval_res.get("confidence_tier", "HIGH"),
                        "confidence_score": eval_res.get("confidence_score", 1.0),
                        "selected": top,
                        "candidates": eval_res.get("scored_candidates") or suggestions,
                        "ambiguous_candidates": eval_res.get("ambiguous_candidates") or [],
                        "discovery_snapshot": snapshot,
                    }
            except Exception:
                pass

        return {
            "category_id": None,
            "category_name": None,
            "status": "Unavailable",
            "selection_status": "UNAVAILABLE",
            "clarification_needed": False,
            "confidence_tier": "LOW",
            "confidence_score": 0.0,
            "selected": None,
            "candidates": [],
            "ambiguous_candidates": [],
            "discovery_snapshot": None,
        }

    @classmethod
    def resolve_category_sync(
        cls,
        query: str,
        intended_use: str = "",
        subtype: str = "",
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """Resolve from live/cached eBay taxonomy with intent-aware candidate scoring."""
        eval_dict = cls.resolve_category_with_evaluation_sync(query, intended_use=intended_use, subtype=subtype)
        cat_id = eval_dict.get("category_id")
        cat_name = eval_dict.get("category_name")
        status = eval_dict.get("status")
        if eval_dict.get("selection_status") == "AMBIGUOUS":
            if cat_id:
                return cat_id, cat_name, "Ambiguous"
            return None, None, "Ambiguous"
        if cat_id:
            return cat_id, cat_name, status or "Taxonomy"
        return None, None, None

    @classmethod
    def detect_ambiguous_product_intent(
        cls,
        query: str,
        active_state: Optional[dict] = None,
    ) -> Optional[dict]:
        """
        Checks whether a user query contains an ambiguous product noun (such as 'window')
        whose actual product type (e.g. complete window vs screen vs replacement glass vs covering)
        must be clarified BEFORE category selection, search, or recommendation ranking.
        """
        q_low = (query or "").lower().strip()
        st = active_state or {}
        known = st.get("known_preferences") or {}

        # If already clarified in session state, do not re-ask
        if (
            st.get("product_type_clarified")
            or known.get("product_subtype")
            or known.get("product_type")
            or known.get("subtype")
            or any(k.endswith("_product_type") for k in known.keys())
        ):
            return None

        combined_context = f"{q_low} {known.get('_product', '')} {st.get('search_query', '')}".lower()

        for key, spec in AMBIGUOUS_PRODUCT_INTENTS.items():
            if re.search(spec["trigger_pattern"], q_low, re.I):
                # If the user already specified a concrete subtype in the query, it is not ambiguous
                if re.search(spec["resolved_subtypes"], combined_context, re.I):
                    return None
                is_home_context = bool(
                    re.search(r"\b(home|house|bedroom|living\s+room|kitchen|bathroom|basement|room|residential|apartment)\b", combined_context)
                )
                return {
                    "is_ambiguous": True,
                    "ambiguous_term": key,
                    "domain_context": "home" if is_home_context else "general",
                    "speech_response": spec["question_home"] if is_home_context else spec["question_general"],
                    "suggested_chips": list(spec["options"]),
                }
        return None

    @classmethod
    async def resolve_with_snapshot(
        cls,
        query: str,
        marketplace: str = "EBAY_US",
        intended_use: str = "",
        subtype: str = "",
        canonical_identity: Optional[Any] = None,
    ) -> Optional[Any]:
        """Resolve category and return structured DiscoverySnapshot."""
        text = str(query or "").strip()
        if not text:
            return None
        try:
            suggestions = await TaxonomyClient.get_category_suggestions(
                text, marketplace, include_offline_fallback=True
            )
            if suggestions:
                eval_res = cls.evaluate_category_candidates(
                    suggestions,
                    query=text,
                    intended_use=intended_use,
                    subtype=subtype,
                    canonical_identity=canonical_identity,
                )
                top = eval_res.get("selected")
                cat_id = str(top.get("categoryId")) if top and top.get("categoryId") else None
                cat_name = str(top.get("categoryName")) if top and top.get("categoryName") else None
                if DiscoverySnapshot is not None and CanonicalProductIdentity is not None:
                    head_n = getattr(canonical_identity, "head_noun", "") if canonical_identity else ""
                    return DiscoverySnapshot(
                        product_identity=CanonicalProductIdentity(
                            name=text,
                            head_noun=head_n,
                        ),
                        resolved_category_id=cat_id if eval_res["selection_status"] != "AMBIGUOUS" else None,
                        resolved_category_name=cat_name if eval_res["selection_status"] != "AMBIGUOUS" else None,
                        confidence_tier=eval_res.get("confidence_tier", "HIGH"),
                        confidence_score=eval_res.get("confidence_score", 1.0),
                        taxonomy_aspects=(),
                        candidates=tuple(
                            CategoryCandidate(
                                category_id=str(c.get("categoryId") or c.get("id")),
                                category_name=str(c.get("categoryName") or c.get("name")),
                                path=tuple(c.get("path") or []),
                                score=float(c.get("relevance_score", 0.0)),
                                confidence_tier=eval_res.get("confidence_tier", "HIGH"),
                                is_leaf=True,
                                selection_status=eval_res["selection_status"],
                            )
                            for c in (eval_res.get("scored_candidates") or [])[:5]
                            if CategoryCandidate is not None
                        ),
                        selection_status=eval_res["selection_status"],
                        clarification_needed=eval_res.get("clarification_needed", False),
                        source="EBAY_TAXONOMY",
                    )
        except Exception as exc:
            logger.debug("resolve_with_snapshot failed: %s", exc)
        return None

    @classmethod
    async def resolve(
        cls,
        query: str,
        marketplace: str = "EBAY_US",
        active_category: Optional[str] = None,
        active_category_id: Optional[str] = None,
        intended_use: str = "",
        subtype: str = "",
        canonical_identity: Optional[Any] = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Resolve from eBay taxonomy with ancestor & intended-use verification."""
        text = str(query or "").strip()
        if not text:
            return None, None
        try:
            suggestions = await TaxonomyClient.get_category_suggestions(
                text, marketplace, include_offline_fallback=False
            )
            if suggestions:
                eval_res = cls.evaluate_category_candidates(
                    suggestions,
                    query=text,
                    intended_use=intended_use,
                    subtype=subtype,
                    canonical_identity=canonical_identity,
                )
                if eval_res["selection_status"] != "AMBIGUOUS" and eval_res["selected"]:
                    top = eval_res["selected"]
                    category_id = top.get("categoryId")
                    category_name = top.get("categoryName")
                    if category_id and category_name:
                        return str(category_id), str(category_name)
                elif eval_res["selection_status"] == "AMBIGUOUS":
                    return None, None
        except Exception as exc:
            logger.debug("Taxonomy category resolution unavailable: %s", exc)
        if active_category_id and active_category and not str(active_category_id).startswith("cat:") and text.casefold() == active_category.casefold():
            return str(active_category_id), str(active_category)
        return None, None
