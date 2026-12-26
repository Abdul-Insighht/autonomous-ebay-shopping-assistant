"""Resolve only real members of the current immutable displayed batch."""
import re
import unicodedata


def listing_key(item):
    return item.get("itemId") or item.get("item_id") or item.get("itemWebUrl") or item.get("snapshot_id")


def resolve_reference(prompt, state):
    from artemis.memory.multi_turn_merger import MultiTurnMerger
    items = state.get("displayed_items") or state.get("items") or []
    if not items:
        return {"status": "unresolved", "reason": "no_current_display_batch"}

    # Spatial screen layout check ONLY for explicit screen observation references
    if re.search(r"\b(?:on\s+(?:my|the)\s+screen)\b", prompt, re.I):
        observed_revision = state.get("display_batch_screen_revision")
        current_revision = state.get("current_screen_revision")
        if observed_revision is None or current_revision is None or observed_revision != current_revision:
            return {"status": "unresolved", "reason": "screen_observation_stale_or_missing"}
        native = [item for item in items if item.get("native_position") is not None]
        if not native or len(native) != len(items):
            return {"status": "unresolved", "reason": "screen_order_not_confirmed"}
        items = sorted(native, key=lambda item: item["native_position"])

    if re.search(r"\b(?:not|except|exclude|instead of)\b", prompt, re.I):
        return {"status": "unresolved", "reason": "negated_reference_requires_clarification"}

    # Multi-Key Visible Batch Resolution (Ordinals, Exact Prices, Color/Tokens, Cheapest, N-grams)
    from backend.conversation.visible_batch import VisibleBatchManager
    batch_mgr = VisibleBatchManager(items)
    batch_res = batch_mgr.resolve(prompt)
    if batch_res.get("status") in {"resolved", "ambiguous"}:
        return batch_res

    # 1. Exact Listing Identity (itemId or itemWebUrl)
    identities = []
    for item in items:
        identifier = str(item.get("itemId") or item.get("item_id") or "")
        url = item.get("itemWebUrl")
        if (identifier and re.search(r"(?<![\w|])" + re.escape(identifier) + r"(?![\w|])", prompt)) or (url and url in prompt):
            identities.append(item)
    if len(identities) == 1:
        return {"status": "resolved", "item": identities[0], "match_type": "listing_identity"}
    if len(identities) > 1:
        return {"status": "ambiguous", "candidates": identities, "criteria": "listing_identity"}

    # 2. Direct Ordinal references ('first', 'second', 'third', 'option 1', 'item 2', 'Option A', 'Select C', etc.)
    ordinal = re.search(r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th)|(?:item|option|result|number)\s*#?(?:\d+|[a-e])|(?:select|choose|pick)\s+[a-c])\b", prompt, re.I)
    if not ordinal and re.fullmatch(r"\s*(?:option\s+)?([a-e])\s*", prompt, re.I):
        letter = re.fullmatch(r"\s*(?:option\s+)?([a-e])\s*", prompt, re.I).group(1).lower()
        index = ord(letter) - ord("a")
    else:
        index = MultiTurnMerger.extract_target_index(prompt) if ordinal else None
    if index is not None:
        if index < 0 or index >= len(items):
            return {"status": "unresolved", "reason": "index_out_of_range"}
        return {"status": "resolved", "item": items[index], "match_type": "ordinal_screen"}

    # 3. Comparative price references ('cheaper', 'cheapest', 'lowest price', 'budget')
    if re.search(r"\b(?:cheaper|cheapest|lowest(?:\s+price)?|most\s+affordable|budget)\b", prompt, re.I):
        def _get_price(it):
            p = it.get("price")
            if isinstance(p, dict) and p.get("value") is not None:
                try:
                    return float(p["value"])
                except (ValueError, TypeError):
                    return float("inf")
            elif isinstance(p, (int, float)):
                return float(p)
            elif isinstance(p, str):
                m = re.search(r"\d+(?:\.\d+)?", p)
                if m:
                    return float(m.group(0))
            return float("inf")
        priced = sorted(items, key=_get_price)
        if priced:
            return {"status": "resolved", "item": priced[0], "match_type": "cheapest"}

    # 4. Brand & Model Title Matching (with category noun stripping and fuzzy model matching)
    clean = unicodedata.normalize("NFKC", prompt).casefold()
    clean = re.sub(r"\bon\s+(?:my\s+|the\s+)?(?:phone|device|screen)\b", " ", clean)
    filler = {"i", "want", "would", "like", "to", "buy", "open", "view", "show", "select", "choose",
              "pick", "take", "get", "the", "a", "an", "one", "item", "option", "listing", "please",
              "this", "that", "it", "can", "you", "me", "now", "on", "my", "screen"}
    words = [w for w in re.findall(r"\w+", clean) if w not in filler]
    if words:
        matches = []
        for item in items:
            title = unicodedata.normalize("NFKC", item.get("title") or "").casefold()
            title_words = re.findall(r"\w+", title)
            # Prefixes or substrings accept incomplete/model names
            if all(any(t.startswith(w) or w in t for t in title_words) for w in words):
                matches.append(item)
        if not matches:
            category_words = set()
            for key in ("product_category", "search_query", "product", "pending_category", "resolved_category_name"):
                val = str(state.get(key) or "").casefold()
                if val:
                    category_words.update(re.findall(r"\w+", val))
            specific_words = [w for w in words if w not in category_words] if category_words else []
            if specific_words:
                for item in items:
                    title = unicodedata.normalize("NFKC", item.get("title") or "").casefold()
                    title_words = re.findall(r"\w+", title)
                    if all(any(t.startswith(w) or w in t for t in title_words) for w in specific_words):
                        matches.append(item)
        if len(matches) == 1:
            return {"status": "resolved", "item": matches[0], "match_type": "brand_model_exact"}
        if len(matches) > 1:
            return {"status": "ambiguous", "candidates": matches, "criteria": " ".join(words)}
        return {"status": "unresolved", "reason": "name_not_in_display_batch"}

    # 5. Conversational demonstratives ('this one', 'that one', 'this')
    demonstrative = re.search(r"\b(?:this|that|it)(?:\s+(?:one|item|listing|option))?\b", prompt, re.I)
    selected = state.get("active_selected_item") or state.get("last_mentioned_item")
    if selected:
        matches = [it for it in items if listing_key(it) and listing_key(it) == listing_key(selected)]
        if len(matches) == 1:
            return {"status": "resolved", "item": matches[0], "match_type": "selected_listing"}
    if demonstrative:
        top_item = state.get("top_item") or items[0]
        return {"status": "resolved", "item": top_item, "match_type": "conversational_reference"}
    if len(items) == 1:
        return {"status": "resolved", "item": items[0], "match_type": "only_displayed_listing"}
    return {"status": "ambiguous", "candidates": items, "criteria": "displayed"}


def resolve_comparison_targets(prompt, state):
    """Resolve two explicitly named displayed listings or one unambiguous pair."""
    items = state.get("displayed_items") or state.get("items") or []
    if len(items) < 2:
        return {"status": "unresolved", "reason": "fewer_than_two_displayed_listings"}
    ordinal_pattern = r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th)|(?:item|option|result|number)\s*\d+)\b"
    mentions = re.findall(ordinal_pattern, prompt, re.I)
    if len(mentions) == 2:
        results = [resolve_reference(mention, state) for mention in mentions]
    elif len(mentions) > 2:
        return {"status": "ambiguous", "reason": "more_than_two_references"}
    else:
        parts = re.split(r"\s+\band\b\s+|\s+\bversus\b\s+|\s+\bvs\.?\s+", prompt, maxsplit=1, flags=re.I)
        if len(parts) == 2:
            left = re.sub(r"^\s*(?:compare|contrast|between)\s+", "", parts[0], flags=re.I)
            results = [resolve_reference(left, state), resolve_reference(parts[1], state)]
        elif len(items) >= 2 and (
            re.search(r"\b(?:options?|top\s*(?:two|2)?|these|those|both|two|them|difference|which\s+one|better\s+(?:for|at))\b", prompt, re.I)
            or prompt.strip().lower() in {
                "compare", "compare options", "compare top two", "compare the two",
                "compare both", "what is the difference", "what's the difference",
                "compare them", "difference"
            }
        ):
            top = state.get("top_item")
            if top and items:
                top_id = top.get("itemId")
                other_items = [it for it in items if it.get("itemId") != top_id]
                if other_items:
                    return {"status": "resolved", "items": [top, other_items[0]]}
            return {"status": "resolved", "items": items[:2]}
        else:
            return {"status": "ambiguous", "reason": "comparison_targets_not_explicit"}
    if any(result.get("status") != "resolved" for result in results):
        return {"status": "ambiguous", "reason": "comparison_reference_unresolved"}
    pair = [result["item"] for result in results]
    if listing_key(pair[0]) and listing_key(pair[0]) == listing_key(pair[1]):
        return {"status": "ambiguous", "reason": "same_listing_twice"}
    return {"status": "resolved", "items": pair}


def resolve_detail_target(prompt, state):
    """Remove question vocabulary before matching a listing name or focus."""
    items = state.get("displayed_items") or state.get("items") or []
    if not items:
        return {"status": "unresolved", "reason": "no_current_display_batch"}
    direct = resolve_reference(prompt, state)
    if direct.get("match_type") == "listing_identity":
        return direct
    if re.search(r"\b(?:on\s+(?:my|the)\s+screen|on\s+(?:my|the)\s+phone)\b", prompt, re.I):
        return direct
    if re.search(r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th)|(?:item|option|result|number)\s*\d+)\b", prompt, re.I):
        return resolve_reference(prompt, state)
    stop = {"what", "which", "how", "does", "do", "is", "are", "has", "have", "about", "tell", "know",
            "much", "many", "its", "of", "for", "on", "in", "the", "this", "that", "one", "item",
            "listing", "details", "detail", "spec", "specs", "specification", "specifications", "price",
            "cost", "condition", "returns", "return", "refund", "shipping", "delivery", "seller", "rating",
            "more"}
    for key in ("product_category", "search_query", "product", "pending_category", "resolved_category_name"):
        val = str(state.get(key) or "").casefold()
        if val:
            stop.update(re.findall(r"\w+", val))
    for it in items:
        for asp in (it.get("aspects") or {}).keys():
            stop.update(re.findall(r"\w+", str(asp).casefold()))
    meaningful = [word for word in re.findall(r"\w+", unicodedata.normalize("NFKC", prompt).casefold())
                  if word not in stop]
    if meaningful:
        ref = resolve_reference(" ".join(meaningful), state)
        if ref.get("status") == "resolved":
            return ref
    selected = state.get("active_selected_item") or state.get("top_item") or state.get("last_mentioned_item")
    if selected:
        matches = [item for item in items if listing_key(item) and listing_key(item) == listing_key(selected)]
        if len(matches) == 1:
            return {"status": "resolved", "item": matches[0], "match_type": "selected_listing"}
        return {"status": "resolved", "item": selected, "match_type": "active_context_listing"}
    if len(items) == 1:
        return {"status": "resolved", "item": items[0], "match_type": "only_displayed_listing"}
    if items:
        return {"status": "resolved", "item": items[0], "match_type": "first_displayed_listing"}
    return {"status": "ambiguous", "reason": "detail_target_not_explicit"}
