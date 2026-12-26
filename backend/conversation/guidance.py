"""Progressive, category-independent guidance without invented buying advice."""
from copy import deepcopy
import re
from uuid import uuid4

from backend.domain.contracts import AdvisoryMode, Operation, PendingQuestion


def advance_guidance(query, state, decision):
    result = deepcopy(state)
    if decision.operation == Operation.ANSWER_SLOT:
        pending = result.get("pending_slot") or {}
        field = pending.get("field") or pending.get("aspect_name") or pending.get("slot_type")
        if field:
            status = preference_status(query)
            result.setdefault("preference_states", {})[field] = status
            result.setdefault("preference_answers", {})[field] = query
            if status == "answered" and field == "use_case":
                result["use_case"] = query
        result.pop("pending_slot", None)
    if decision.advisory_mode not in {AdvisoryMode.BROAD_DISCOVERY, AdvisoryMode.GUIDED_DISCOVERY}:
        return result, None
    known = result.get("preference_states", {})
    if result.get("use_case") or known.get("use_case") or result.get("requirements") or result.get("aspect_filters") or result.get("pending_category"):
        return result, None

    # Dynamic Commodity & Consumable Guard: Never interrogate consumable food, personal care, stationery, or commodities with "mainly use it for"
    prod_lower = (result.get("product_category") or result.get("search_query") or "").lower()
    COMMODITY_CONSUMABLE_TOKENS = (
        "food", "grocery", "groceries", "pantry", "beverage", "drink", "snack", "candy",
        "spice", "nut", "tea", "coffee", "fragrance", "perfume", "cologne", "soap", "oil",
        "care", "supply", "supplies", "shampoo", "lotion", "cream", "cosmetic", "cosmetics",
        "makeup", "vitamin", "vitamins", "supplement", "supplements", "cleaning", "detergent",
        "stationery", "paper", "pen", "pens", "pencil", "pencils", "battery", "batteries",
        "tape", "sponge", "towel", "candle", "candles", "deodorant", "toothpaste"
    )
    is_non_utility_commodity = bool(
        any(re.search(rf"\b{re.escape(w)}\b", prod_lower) for w in COMMODITY_CONSUMABLE_TOKENS)
    )
    if is_non_utility_commodity:
        return result, None

    question = PendingQuestion(question_id=uuid4().hex, intent_id=result.get("intent_id"),
                               field="use_case", answer_type="text",
                               text="What will you mainly use it for? You can also ask me to show options now.")
    result["pending_slot"] = question.model_dump(mode="json")
    result["advisory_mode"] = AdvisoryMode.GUIDED_DISCOVERY.value
    return result, question


def preference_status(query):
    from backend.conversation.adaptive_interview import parse_user_directives

    q = query.strip().casefold().rstrip(".!?")
    if re.fullmatch(r"(?:just\s+)?(?:show(?:\s+me)?|find|search(?:\s+for)?)\s+(?:the\s+)?(?:options|products|listings)(?:\s+now)?", q):
        return "delegated"
    if q in {"you decide", "choose for me", "show options", "show options now", "show me options", "recommend for me"}:
        return "delegated"
    if q in {"skip", "no preference", "don't ask", "prefer not to say"}:
        return "declined"
    if "flexible" in q or q in {"any", "anything", "doesn't matter", "does not matter"}:
        return "flexible"
    spec_text, directives = parse_user_directives(query)
    if not spec_text:
        if directives.get("delegated") or directives.get("immediate_search"):
            return "delegated"
        if directives.get("skip_optional"):
            return "declined"
        if directives.get("flexible"):
            return "flexible"
    return "answered"


def matches_pending_question(query, pending):
    """Validate an answer against the pending question's declared shape."""
    if preference_status(query) != "answered":
        return True
    answer = query.strip().casefold().rstrip(".!?")
    choices = pending.get("offered_options") or ()
    if choices:
        if any(answer == str(choice).strip().casefold() for choice in choices):
            return True
        answer_tokens = {w for w in re.findall(r"\w+", answer)}
        if answer_tokens:
            for choice in choices:
                choice_tokens = {w for w in re.findall(r"\w+", str(choice).casefold())}
                if answer_tokens & choice_tokens:
                    return True
        # If pending slot is an open preference or discovery category question (like category_choice, use_case, brand_budget, topic),
        # a substantive answer or preference specification from the user is acceptable
        f_name = str(pending.get("field") or pending.get("slot_type") or "").lower()
        is_open = (
            any(k in f_name for k in ["category", "use_case", "subject", "topic", "specialty", "need", "brand", "budget", "choice", "preference"])
            or pending.get("answer_type") != "choice"
            or bool(re.search(r"\b(?:want|looking|suggest|show|find|recommend|need|prefer|like|under|cheap|best|fresh|sweet|raw|edible|new|used)\b", answer))
        )
        if is_open:
            ACTION_WORDS = {"open", "select", "view", "checkout", "cart", "scroll", "buy", "pick", "choose", "compare", "versus", "comparison", "explain", "detail", "details"}
            first_word = answer.split()[0] if answer.split() else ""
            if first_word not in ACTION_WORDS:
                return True
        return False
    kind = (pending.get("answer_type") or "text").casefold()
    if kind in {"number", "numeric", "price"}:
        return bool(re.fullmatch(r"(?:[$£€¥₹₩₽₪₫]\s*)?\d[\d,]*(?:\.\d+)?(?:\s*(?:usd|gbp|eur|cad|aud|inr|jpy|cny|pkr|dollars?|bucks|pounds?|euros?|rupees?|cents?))?", answer))
    if kind in {"boolean", "yes_no"}:
        return answer in {"yes", "no", "true", "false", "yep", "nope", "sure"}
    ACTION_WORDS = {"open", "select", "view", "checkout", "cart", "scroll", "buy"}
    first_word = answer.split()[0] if answer.split() else ""
    if first_word in ACTION_WORDS:
        return False
    return bool(answer)


def answer_aspect_inquiry(query, state):
    """Answer from displayed listing facts without a category brand registry."""
    items = state.get("displayed_items") or state.get("items") or []
    names = {key for item in items if isinstance(item, dict)
             for key in (item.get("aspects") or {})}
    names.add("brand")
    mentioned = [name for name in names if re.search(r"\b" + re.escape(name) + r"s?\b", query, re.I)]
    if not mentioned:
        return "I don't have confirmed values for that attribute in the current listings yet."
    field = max(mentioned, key=len)
    values = []
    for item in items:
        if not isinstance(item, dict):
            continue
        aspects = item.get("aspects") or {}
        raw = item.get("brand") if field.casefold() == "brand" else next(
            (value for name, value in aspects.items() if name.casefold() == field.casefold()), None)
        for value in (raw if isinstance(raw, list) else [raw]):
            if isinstance(value, str) and value.strip() and value.casefold() not in {v.casefold() for v in values}:
                values.append(value.strip())
    if values:
        return f"Among the current listings, I can confirm {field} values: {', '.join(values[:5])}."
    return f"I don't have confirmed {field} values in the current listings yet. I can search and check the results."


# Deprecated compatibility export; empty to eliminate static brand registries
POPULAR_CATEGORY_BRANDS: dict[str, list[str]] = {}


def get_aspect_inquiry_guidance(query, state):
    """Provides direct, consultative guidance and chips for aspect/brand inquiries.

    Answers from displayed listing facts first. If no items are displayed yet,
    offers popular brand chips directly instead of forcing a budget questionnaire.
    """
    items = state.get("displayed_items") or state.get("items") or []
    base_answer = answer_aspect_inquiry(query, state)

    # Check if confirmed values exist from listing facts
    if "Among the current listings" in base_answer:
        names = {key for item in items if isinstance(item, dict) for key in (item.get("aspects") or {})}
        names.add("brand")
        mentioned = [name for name in names if re.search(r"\b" + re.escape(name) + r"s?\b", query, re.I)]
        field = max(mentioned, key=len) if mentioned else "brand"
        values = []
        for item in items:
            if not isinstance(item, dict):
                continue
            aspects = item.get("aspects") or {}
            raw = item.get("brand") if field.casefold() == "brand" else next(
                (value for name, value in aspects.items() if name.casefold() == field.casefold()), None)
            for value in (raw if isinstance(raw, list) else [raw]):
                if isinstance(value, str) and value.strip() and value.casefold() not in {v.casefold() for v in values}:
                    values.append(value.strip())
        chips = values[:5] + ["Show all options"]
        speech = f"Among the current listings, confirmed {field} options are {', '.join(values[:5])}. Which one would you like to explore?"
        return {
            "speech_response": speech,
            "suggested_chips": chips,
            "status": "answered_from_listing_evidence",
            "field": field,
        }

    # If no confirmed listing evidence yet, identify target category
    from artemis.gateway.turn_classifier import TurnIntentClassifier
    detected_in_q = TurnIntentClassifier.detect_product_category(query)
    cur_task = state.get("current_task_state") or state.get("active_task") or {}
    target_cat = (
        detected_in_q
        or cur_task.get("category")
        or cur_task.get("resolved_category_name")
        or cur_task.get("product")
        or cur_task.get("product_head")
        or state.get("category")
        or state.get("resolved_category_name")
        or state.get("product_category")
        or state.get("pending_category")
        or state.get("product")
    )

    if not target_cat:
        raw_text = (cur_task.get("search_query") or state.get("search_query") or "").lower().strip()
        if raw_text:
            target_cat = raw_text
        else:
            cand = re.sub(r"^(?:what|which|show|list|tell|give|any|are|the|some|available|popular|top|good|brands?|options?|types?|for|of|in)\s+", "", (query or "").lower(), flags=re.I).strip()
            cand = re.sub(r"\b(?:brands?|options?|types?)\b", "", cand, flags=re.I).strip()
            # Suppress conversational / question words from being treated as a category name
            if cand and not re.search(r"\b(?:which|what|how|is|are|best|good|better|popular|top|recommend|suggest|portalble|portable)\b", cand, re.I):
                if len(cand.split()) <= 4:
                    target_cat = cand

    if not target_cat:
        speech = "Which product category are you looking for brands for? You can name any product you are shopping for."
        chips = ["Show all options"]
        return {
            "speech_response": speech,
            "suggested_chips": chips,
            "status": "awaiting_category_clarification",
            "field": "category",
        }

    evidence = state.get("search_evidence") or {}
    popular_brands = evidence.get("popular_brands") or []
    aspect_brands = list((evidence.get("aspect_distributions") or {}).get("Brand", {}).keys())
    pop_brands = popular_brands or aspect_brands

    # Dynamic Category-Aware Taxonomy Grounding for brands
    if not pop_brands and target_cat:
        try:
            from backend.ebay.category_resolver import CategoryResolver
            from backend.ebay.aspect_discovery import AspectDiscovery
            cat_id, _, _ = CategoryResolver.resolve_category_sync(target_cat)
            if cat_id:
                tax_brands = AspectDiscovery.get_category_aspect_values_sync(cat_id, "Brand")
                valid_tax_brands = AspectDiscovery.filter_valid_brands(tax_brands, target_cat, category_id=cat_id)
                if valid_tax_brands:
                    pop_brands = valid_tax_brands
        except Exception:
            pass

    if not pop_brands:
        pop_brands = POPULAR_CATEGORY_BRANDS.get(target_cat) or []

    cur_brand = state.get("brand") or (state.get("aspect_filters") or {}).get("Brand")
    cur_brand_str = (cur_brand[0] if isinstance(cur_brand, list) and cur_brand else str(cur_brand or "")).strip().lower()
    if cur_brand_str and any(w in (query or "").lower() for w in ("other", "different", "else", "alternative")):
        alt_brands = [b for b in pop_brands if b.lower() != cur_brand_str]
        if alt_brands:
            pop_brands = alt_brands

    cat_label = target_cat
    if target_cat:
        cat_lower = str(target_cat).lower()
        if "laptop" in cat_lower or "netbook" in cat_lower:
            base_label = "laptops"
        elif "shoe" in cat_lower or "sneaker" in cat_lower:
            base_label = "shoes"
        elif "phone" in cat_lower or "smartphone" in cat_lower:
            base_label = "smartphones"
        elif "camera" in cat_lower:
            base_label = "cameras"
        else:
            base_label = str(target_cat).rstrip("s") + "s" if not str(target_cat).endswith("s") else str(target_cat)

        q_low = (query or "").lower()
        detected_modifiers = []
        for mod in ("portable", "lightweight", "gaming", "office", "budget", "refurbished", "wireless"):
            if re.search(rf"\b{mod}\b", q_low) or (mod == "portable" and "portalble" in q_low):
                detected_modifiers.append(mod)
        if detected_modifiers:
            cat_label = f"{' '.join(detected_modifiers)} {base_label}"
        else:
            cat_label = base_label
    if pop_brands:
        speech = f"For {cat_label}, popular brands include {', '.join(pop_brands[:4])}. Which brand would you like to explore, or should I show all available options?"
        chips = pop_brands[:5] + ["Show all options"]
    else:
        speech = f"For {cat_label}, would you like me to show top-rated options, popular best-sellers, or search for a specific brand?"
        chips = ["Top rated", "Best sellers", "Show all options"]
    return {
        "speech_response": speech,
        "suggested_chips": chips,
        "status": "popular_brand_guidance",
        "field": "brand",
    }
