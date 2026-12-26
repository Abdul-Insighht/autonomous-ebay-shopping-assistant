"""Use actual Popular Filters shortcuts; final proof still comes from native state."""
import asyncio
import re

from backend.filters.native_control_executor import value_key
from backend.filters.native_menu_graph import box
from backend.filters.native_menu_navigator import NativeMenuNavigator
from backend.filters.search_resolver import concept


# Strict semantic guardrails for Popular Filter chips:
# Prevents false positive matching between similar-sounding but semantically distinct filters.
POPULAR_TOGGLE_SEMANTICS = {
    "authorized_seller": {
        "exact_patterns": [r"^authorized\s+sellers?$", r"^authorized$"],
        "disallowed_patterns": [r"top\s*rated", r"refurbished", r"certified"],
    },
    "free_returns": {
        "exact_patterns": [r"^free\s+returns?$"],
        "disallowed_patterns": [r"returns\s+accepted", r"buyer\s+pays"],
    },
    "free_shipping": {
        "exact_patterns": [r"^free\s+shipping$"],
        "disallowed_patterns": [],
    },
    "sold_items": {
        "exact_patterns": [r"^sold\s+items?$", r"^sold$"],
        "disallowed_patterns": [r"completed"],
    },
    "completed_items": {
        "exact_patterns": [r"^completed\s+items?$", r"^completed$"],
        "disallowed_patterns": [r"sold"],
    },
    "deals_and_savings": {
        "exact_patterns": [r"^deals?\s*(?:&\s*savings)?$", r"^deals?$"],
        "disallowed_patterns": [r"sale", r"special\s+offers?"],
    },
}


async def apply_popular_filters(session, constraints):
    """
    Tier 2 Execution:
    Inspects visible Popular Filter chips on the search results screen before opening
    the full filter menu drawer. Applies exact semantic matches with zero false-positives.
    """
    navigator = NativeMenuNavigator(session, max_observations=24)
    requests = []

    # 1. Aspect Requests (single value requirements)
    resolved_aspects = (constraints.get("resolved_filters") or {}).get("aspect_filters")
    aspects = resolved_aspects if resolved_aspects else (constraints.get("aspect_filters") or (constraints.get("parser_candidates") or {}).get("aspect_filters") or {})
    for field, values in aspects.items():
        values = values if isinstance(values, list) else [values]
        if len(values) == 1:
            requests.append((field, values[0]))

    for requirement in (constraints.get("requested_intent") or {}).get("requirements", []):
        if requirement.get("operator", "eq") == "eq" and not isinstance(requirement["value"], (list, bool)):
            value = str(requirement["value"]) + (" " + requirement["unit"] if requirement.get("unit") else "")
            requests.append((requirement["field"], value))

    # 2. Toggle Requests (e.g. Authorized Sellers, Free Returns, Sold Items)
    for toggle_key in POPULAR_TOGGLE_SEMANTICS:
        if constraints.get(toggle_key) is True:
            requests.append((toggle_key, True))
    delivery_opts = constraints.get("delivery_options") or []
    if "Free Returns" in delivery_opts and ("free_returns", True) not in requests:
        requests.append(("free_returns", True))
    if "Free Shipping" in delivery_opts and ("free_shipping", True) not in requests:
        requests.append(("free_shipping", True))

    session.popular_filter_events = []
    await navigator.observe()
    deadline = asyncio.get_running_loop().time() + 2
    while navigator.graph.current["kind"] == "UNKNOWN" and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(.15)
        await navigator.observe()

    if navigator.graph.current["kind"] != "RESULTS":
        return []

    attempted = set()
    for _ in range(4):
        match = None
        for control in navigator.graph.current["controls"]:
            if control["role"] != "POPULAR_OPTION" or not control["enabled"]:
                continue

            chip_label = control["label"].strip()
            chip_label_lower = chip_label.lower()
            prefix, separator, value = chip_label.partition(":")

            possible = {}
            def _clean_val(v):
                s = str(v).lower()
                s = re.sub(r"\s*(?:in|inch|\"|cm|mm|gb|tb)\b", "", s).strip()
                return s

            for field, wanted in requests:
                # A. Boolean toggle chip matching with strict semantic guardrails
                if wanted is True:
                    semantics = POPULAR_TOGGLE_SEMANTICS.get(field)
                    if semantics:
                        # Reject disallowed confusable patterns (e.g. "Top Rated" for "Authorized Seller")
                        if any(re.search(dp, chip_label_lower) for dp in semantics["disallowed_patterns"]):
                            continue
                        # Accept exact matches
                        if any(re.search(ep, chip_label_lower) for ep in semantics["exact_patterns"]):
                            possible[field] = (field, True)
                    continue

                # B. Aspect chip matching
                # Disallow accessory / compatibility prefixes for brands/models (e.g. "For Apple")
                if re.search(r"\b(?:for|compatible\s+with)\b", chip_label_lower):
                    continue

                chip_val = value if separator else prefix
                val_match = (
                    value_key(chip_val) == value_key(wanted) or
                    _clean_val(chip_val) == _clean_val(wanted) or
                    bool(re.search(r"\b" + re.escape(str(wanted).lower()) + r"\b", str(chip_val).lower()))
                )
                concept_match = (not separator or concept(prefix) == concept(field))
                if val_match and concept_match:
                    possible[concept(field)] = (field, wanted)

            if len(possible) == 1:
                field, wanted = next(iter(possible.values()))
                cache_key = (concept(field) if wanted is not True else field, str(wanted))
                if cache_key not in attempted:
                    match = (control, field, wanted)
                    break

        if not match:
            break

        control, field, wanted = match
        cache_key = (concept(field) if wanted is not True else field, str(wanted))
        attempted.add(cache_key)

        # Revalidate this exact shortcut, not the first matching resource ID.
        await navigator.observe()
        current, node = navigator.graph.find_current(locator=control["locator"], roles={"POPULAR_OPTION"})
        bounds = box(node) if node else None
        if not current or not bounds or min(bounds[2]-bounds[0], bounds[3]-bounds[1]) < 12:
            continue

        await session.tap_screen_point((bounds[0]+bounds[2])//2, (bounds[1]+bounds[3])//2,
                                       "Apply observed Popular Filters shortcut: " + control["label"])
        session.popular_filter_events.append({
            "field": field,
            "value": wanted,
            "label": control["label"],
            "status": "TAPPED_PENDING_NATIVE_VERIFICATION"
        })

        # The shortcut starts a search reload; wait for its native results count
        # before touching another control. No uncertain shortcut is tapped twice.
        deadline = asyncio.get_running_loop().time() + 2
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(.1)
            nodes, state = await navigator.observe()
            if state["kind"] == "RESULTS":
                break
        else:
            break

    # Return tapped popular filter shortcuts for caller visibility while preserving native verification
    return [f"{e['field']}: {e['value']}" for e in getattr(session, "popular_filter_events", []) if e.get("status") == "TAPPED_PENDING_NATIVE_VERIFICATION"]
