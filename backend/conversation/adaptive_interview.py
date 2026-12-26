"""Universal Adaptive Interview & Search Readiness Engine (Phase 3).

Provides dynamic, category-independent attribute discovery, question selection,
and search-readiness evaluation across arbitrary eBay product categories by
combining:
  1. Current product category and subtype signals
  2. User's intended use / functional context
  3. Verified eBay Taxonomy category aspects (TaxonomyClient / AspectDiscovery)
  4. Existing item-specific evidence (search results, clusters, observed specs)
  5. Contextual product reasoning (explicitly separated from verified taxonomy facts)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Any, Dict, List, Optional, Tuple


class AttributeTier(str, Enum):
    """Impact classification for discovered product attributes."""

    ESSENTIAL = "essential"
    HIGH_VALUE = "high_value"
    OPTIONAL = "optional"
    IRRELEVANT = "irrelevant"


class AttributeCategory(str, Enum):
    """Classification of product attributes distinguishing discoverable facts from personal buyer input."""

    PRODUCT_FACT = "product_fact"  # Discoverable from listings/catalog (flight time, resolution, RAM, CPU)
    BUYER_PREFERENCE = "buyer_preference"  # Subjective buyer choices (brand, finish, condition, use case, budget)
    CRITICAL_PERSONAL_FACT = "critical_personal_fact"  # Non-inferrable personal fit (shoe size, vehicle make/model)
    UNVERIFIABLE = "unverifiable"  # Seller metadata noise (MPN, UPC, FCC ID, Unit Quantity)


class AttributeProvenance(str, Enum):
    """Evidence origin distinguishing verified eBay data from contextual reasoning."""

    VERIFIED_TAXONOMY = "verified_taxonomy"
    ITEM_EVIDENCE = "item_evidence"
    USER_INTENT = "user_intent"
    CONTEXTUAL_KNOWLEDGE = "contextual_knowledge"


class EvidenceSource(str, Enum):
    """Origin of attribute information in the dual-matrix model."""

    LISTING_EVIDENCE = "listing_evidence"
    USER_EXPLICIT = "user_explicit"
    TAXONOMY_DEFAULT = "taxonomy_default"
    EXTERNAL_FACT = "external_fact"
    UNKNOWN = "unknown"


class DecisionRelevance(str, Enum):
    """Purchasing, fitment, and utility relevance of an attribute in the dual-matrix model."""

    CRITICAL_FITMENT_SAFETY = "critical_fitment_safety"
    HIGH_UTILITY = "high_utility"
    OPTIONAL_PREFERENCE = "optional_preference"
    NOISE_IRRELEVANT = "noise_irrelevant"


class SearchReadinessOutcome(str, Enum):
    """Category-independent readiness policy outcomes."""

    ASK_CLARIFICATION = "ASK_CLARIFICATION"
    ASK_PREFERENCE = "ASK_PREFERENCE"
    SEARCH_READY = "SEARCH_READY"
    SEARCH_WITH_UNCERTAINTY = "SEARCH_WITH_UNCERTAINTY"


class InterviewOutcome(str, Enum):
    """Outcomes of the decoupled Interview Readiness Gate."""

    ASK_CLARIFICATION = "ASK_CLARIFICATION"
    ASK_PREFERENCE = "ASK_PREFERENCE"
    NO_INTERVIEW = "NO_INTERVIEW"


class SearchOutcome(str, Enum):
    """Outcomes of the decoupled Search Readiness Gate."""

    PRELIMINARY_SEARCH_READY = "PRELIMINARY_SEARCH_READY"
    SEARCH_READY = "SEARCH_READY"
    SEARCH_WITH_UNCERTAINTY = "SEARCH_WITH_UNCERTAINTY"
    DEFER_SEARCH = "DEFER_SEARCH"


class RecommendationOutcome(str, Enum):
    """Outcomes of the decoupled Recommendation Readiness Gate."""

    CONFIDENT_RECOMMENDATION = "CONFIDENT_RECOMMENDATION"
    TENTATIVE_RECOMMENDATION = "TENTATIVE_RECOMMENDATION"
    PIVOT_TO_OPTIONS = "PIVOT_TO_OPTIONS"


TAXONOMY_NOISE_ASPECTS: frozenset[str] = frozenset(
    {
        "mpn",
        "upc",
        "ean",
        "isbn",
        "gtin",
        "epid",
        "sku",
        "custom bundle",
        "bundle description",
        "california prop 65 warning",
        "prop 65",
        "unit quantity",
        "unit type",
        "country/region of manufacture",
        "country of manufacture",
        "modified item",
        "modification description",
        "manufacturer part number",
        "oe/oem part number",
        "interchange part number",
        "part number",
        "personalize",
        "personalized",
        "personalization instructions",
        "manufacturer warranty",
        "package height",
        "package width",
        "package length",
        "package depth",
        "package dimensions",
        "package weight",
        "shipping weight",
        "gross weight",
        "fcc id",
        "fcc",
        "fcc registration number",
    }
)

_TAXONOMY_NOISE_ASPECT_RE = re.compile(
    r"\b(?:"
    r"mpn|upc|ean|isbn|gtin|epid|sku|"
    r"(?:part|serial|model|oem|interchange)\s*number|"
    r"prop\s*65|fcc|rohs|ce\s*mark|warning|regulatory|compliance|"
    r"bundle|unit\s*(?:quantity|type)|country\s+of\s+manufacture|modified\s*item|modification|personaliz|"
    r"(?:package|shipping|gross)\s*(?:height|width|length|depth|weight|dimension\w*)"
    r")\b",
    re.I,
)


def is_taxonomy_noise_aspect(name: Any, category_or_product: Optional[str] = None) -> bool:
    """Dynamically determine whether an aspect is catalog/seller/regulatory noise across all product categories."""
    if not name:
        return False


    low = str(name).strip().lower()
    if low in TAXONOMY_NOISE_ASPECTS or bool(_TAXONOMY_NOISE_ASPECT_RE.search(low)):
        return True

    # Physical dimensions and formatting are dynamically validated against category taxonomy metadata:
    if category_or_product:
        try:
            from artemis.ai.attribute_relevance import AttributeRelevanceEngine
            rel = AttributeRelevanceEngine.calculate_relevance(str(name), product=str(category_or_product))
            # Aspect is relevant and valid for this category if relevance >= 0.20
            return rel < 0.20
        except Exception:
            pass

    # Unanchored physical dimensions and listing formats without category context are excluded from generic interrogation:
    if low in {
        "item height", "item width", "item length", "item depth", "item weight",
        "item dimensions", "dimensions", "format", "package height", "package width",
        "package length", "package depth", "package dimensions", "package weight",
        "shipping weight", "gross weight"
    }:
        return True

    return False




TAXONOMY_NOISE_VALUES: frozenset[str] = frozenset(
    {
        "prop 65",
        "n/a",
        "na",
        "unknown",
        "other",
        "not specified",
        "does not apply",
        "none",
        "unbranded",
        "generic",
        "see description",
        "null",
        "undefined",
    }
)

_TAXONOMY_NOISE_VALUE_RE = re.compile(
    r"^(?:n/a|na|none|unknown|other|not\s+specified|does\s+not\s+apply|unbranded|generic|prop\s*65|see\s+description|null|undefined)$",
    re.I,
)


def is_taxonomy_noise_value(value: Any) -> bool:
    """Dynamically determine whether an aspect value is an uninformative placeholder across any category."""
    if value is None:
        return True
    val_str = str(value).strip().lower()
    return val_str in TAXONOMY_NOISE_VALUES or bool(_TAXONOMY_NOISE_VALUE_RE.match(val_str))


DELEGATION_VALUES: frozenset[str] = frozenset(
    {
        "you decide",
        "you decide the rest",
        "you decide everything",
        "you decide all",
        "you decide what",
        "you pick",
        "you pick the rest",
        "you pick one",
        "choose for me",
        "recommend for me",
        "up to you",
        "whatever you think",
        "whatever you works",
        "whatever you want",
        "whatever works",
        "pick for me",
        "your choice",
        "your call",
        "you choose",
        "let the agent decide",
        "delegate",
        "delegated",
        "skip",
        "no preference",
        "you can decide",
        "you can decide the rest",
        "you can pick",
        "you can pick the rest",
        "you will decide",
        "you will decide the rest",
        "you suggest",
        "you can suggest",
        "suggest for me",
        "i don't know",
        "i dont know",
        "i don't know you suggest",
        "i dont know you suggest",
        "not sure",
        "unsure",
        "i'm not sure",
        "im not sure",
        "dealer's choice",
        "dealers choice",
        "agent's choice",
        "agents choice",
        "leave it to you",
        "i leave it to you",
    }
)

DELEGATION_PREFIXES: tuple[str, ...] = (
    "you decide",
    "you pick",
    "you suggest",
    "you can decide",
    "you can pick",
    "you can suggest",
    "you will decide",
    "you will pick",
    "choose for me",
    "recommend for me",
    "suggest for me",
    "up to you",
    "whatever",
    "pick for me",
    "your choice",
    "your call",
    "you choose",
    "let the agent decide",
    "i am flexible",
    "im flexible",
    "i don't know",
    "i dont know",
    "not sure",
    "i'm not sure",
    "im not sure",
    "leave it to you",
)

_DELEGATION_INTENT_RE = re.compile(
    r"\b(?:"
    r"you\s+(?:can\s+|will\s+)?(?:decide|pick|choose|suggest|select)(?:\s+(?:the\s+rest|everything|all|one|for\s+me))?|"
    r"(?:choose|pick|suggest|recommend|select)\s+for\s+me|"
    r"up\s+to\s+you|your\s+(?:choice|call)|you\s+choose|"
    r"whatever\s+(?:you\s+)?(?:think|works?|want|prefer)|whatever\s+works|"
    r"let\s+(?:the\s+)?agent\s+decide|"
    r"no\s+preference|not\s+sure|unsure|i'?m\s+not\s+sure|"
    r"i\s+don'?t\s+know(?:\s+you\s+suggest)?|"
    r"leave\s+it\s+(?:up\s+)?to\s+you|dealer'?s\s+choice|agent'?s\s+choice|"
    r"delegate|delegated|skip"
    r")\b",
    re.I,
)


def is_delegation_value(value: Any) -> bool:
    """Return True when a stored attribute value is a delegation control intent.

    Phrases like ``"You decide"``, ``"Choose for me"``, ``"Up to you"`` are user
    delegation directives, NOT brands, product models or hard constraints. They must
    never be persisted into or served as a brand / requirement value.
    """
    if value is None:
        return False


    text = re.sub(r"\s+", " ", str(value).strip().lower()).strip(" .!?")
    if not text:
        return False


    if text in DELEGATION_VALUES:
        return True
    if any(text == prefix or text.startswith(prefix) for prefix in DELEGATION_PREFIXES if prefix):
        return True
    return bool(_DELEGATION_INTENT_RE.search(text))


def _fuzzy_word_match(w1: str, w2: str) -> bool:
    """Return True if two words match exactly, share a prefix >= 4 chars, or have Levenshtein dist <= 2."""
    if w1 == w2:
        return True
    if len(w1) >= 4 and len(w2) >= 4 and (w1[:4] == w2[:4]):
        return True
    if abs(len(w1) - len(w2)) <= 2 and min(len(w1), len(w2)) >= 3:
        d = [[0] * (len(w2) + 1) for _ in range(len(w1) + 1)]
        for i in range(len(w1) + 1):
            d[i][0] = i
        for j in range(len(w2) + 1):
            d[0][j] = j
        for i in range(1, len(w1) + 1):
            for j in range(1, len(w2) + 1):
                cost = 0 if w1[i - 1] == w2[j - 1] else 1
                d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
        max_dist = 2 if max(len(w1), len(w2)) >= 5 else 1
        return d[len(w1)][len(w2)] <= max_dist
    return False




def match_offered_option(utterance: str, options: Any) -> Optional[str]:
    """Robust category-independent matcher between user answer and pending offered options.

    Supports exact match, substring containment, and fuzzy token overlap with minor misspellings.
    """
    if not utterance or not options:
        return None
    u_low = str(utterance).lower().strip()
    u_toks = [w for w in re.findall(r"[a-z0-9]+", u_low) if w not in {"the", "a", "an", "i", "want", "for", "with", "please"}]
    best: Optional[str] = None
    best_score = 0
    for o in options:
        o_str = str(o).strip()
        o_low = o_str.lower()
        if o_low in u_low or u_low in o_low:
            return o_str
        o_toks = [w for w in re.findall(r"[a-z0-9]+", o_low) if w not in {"the", "a", "an", "i", "want", "for", "with", "please"}]
        score = sum(1 for uw in u_toks if any(_fuzzy_word_match(uw, ow) for ow in o_toks))
        if score > best_score:
            best_score = score
            best = o_str
    return best if best_score > 0 else None


_DIRECTIVE_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "immediate_search",
        re.compile(
            r"\b(?:just\s+)?(?:search(?:\s+for)?(?:\s+it)?(?:\s+now)?|show(?:\s+me)?\s+(?:the\s+)?(?:options|products|listings|results)(?:\s+now)?|find(?:\s+me)?\s+(?:options|listings|results)(?:\s+now)?|skip\s+(?:the\s+)?(?:questions?|details?)(?:[,\s]+(?:and\s+)?search)?)\b"
            r"|\b(?:actually\s+)?(?:show|find)\s+me\b"
            r"|\b(?:suggest|show|give|find)(?:\s+me)?\s+(?:some\s+|the\s+)?best\b",
            re.I,
        ),
    ),
    (
        "delegated",
        re.compile(
            r"\b(?:you\s+(?:can\s+)?(?:decide|suggest|pick|choose)(?:\s+(?:the\s+)?rest)?|decide\s+(?:the\s+)?rest(?:\s+for\s+me)?|you\s+pick(?:\s+(?:the\s+)?rest)?|choose\s+for\s+me|recommend\s+for\s+me|suggest\s+for\s+me|up\s+to\s+you|whatever\s+(?:you\s+think|works(?:\s+best)?)|pick\s+for\s+me|your\s+choice|i\s+don'?t\s+know|(?:i'?m\s+|i\s+am\s+)?not\s+sure|unsure)\b",
            re.I,
        ),
    ),
    (
        "skip_optional",
        re.compile(
            r"\b(?:skip(?:\s+(?:this|that|optional(?:\s+questions?)?|the\s+rest))?|no\s+preference|don'?t\s+(?:mind|care|ask)|prefer\s+not\s+to\s+say|either\s+(?:is\s+fine|works)|anything\s+is\s+fine|nothing\s+else)\b",
            re.I,
        ),
    ),
    (
        "flexible",
        re.compile(
            r"\b(?:i'?m\s+)?flexible\b|\bopen\s+to\s+(?:any(?:thing)?|either)\b|\bdoesn'?t\s+matter\b|\bdoes\s+not\s+matter\b",
            re.I,
        ),
    ),
)

_FINISH_TONE_RE = re.compile(
    r"\b("
    r"walnut|oak|mahogany|cherry|maple|birch|teak|ash|espresso|ebony|pine|bamboo|cedar|rosewood|"
    r"natural\s+wood|dark\s+wood|light\s+wood|"
    r"matte\s+black|matte\s+white|space\s+gray|space\s+grey|rose\s+gold|starlight|midnight|"
    r"matte|glossy|gloss|satin|semi-gloss|metallic|chrome|brushed\s+nickel|stainless|bronze|brass|copper|pewter|"
    r"anodized|powder\s+coated|galvanized|polished|textured|distressed|antique|rustic|stained|unfinished|varnished|"
    r"black|white|gray|grey|brown|beige|tan|cream|ivory|navy|blue|red|green|olive|yellow|orange|purple|pink|silver|gold|bronze|charcoal"
    r")\b(?:\s+(?:finish|tone|stain|color|colour|look|style|coating|sheen))?",
    re.I,
)
_ERGONOMIC_SIGNAL_RE = re.compile(
    r"\b("
    r"ergonomic|orthopedic|orthotic|posture|supportive|contoured|comfort|"
    r"lumbar(?:\s+support)?|back\s+support|wrist\s+rest|palm\s+rest|split\s+keyboard|"
    r"cushion(?:ed|ing)?|padded|padding|memory\s+foam|gel\s+pad|"
    r"adjustable(?:\s+(?:height|angle|tilt|strap|armrest))?|swivel|reclin(?:ing|er)|"
    r"mesh\s+back|high\s+back|mid\s+back|headrest|armrests?|arm\s+rests?|"
    r"shock\s+absorb(?:ing|tion)?|breathable|anti-fatigue"
    r")\b",
    re.I,
)
_OFFICE_USE_RE = re.compile(
    r"\b(?:"
    r"office(?:\s+work)?|home\s+office|desk\s+work|remote\s+work|work\s+from\s+home|wfh|workstation|studying|study|"
    r"gaming|prolonged\s+sitting|long\s+hours|all\s+day|driving|commute|long\s+flights?|standing\s+desk"
    r")\b",
    re.I,
)
_WORK_POSTURE_CONTEXT_RE = _OFFICE_USE_RE
_HOST_COMPAT_NOUN_RE = re.compile(
    r"\b(?:"
    r"mount|holder|cradle|stand|bracket|base|dock|docking\s+station|"
    r"case|cover|sleeve|skin|pouch|bag|housing|chassis|enclosure|bezel|"
    r"charger|adapter|cable|cord|plug|connector|power\s+supply|"
    r"remote|remote\s+control|controller|stylus|pen|switch|"
    r"pad|pads|mat|mats|cushion|cushions|earpads?|ear\s+tips?|"
    r"rotor|rotors|caliper|calipers|strut|struts|shock|shocks|spark\s+plug|wiper|wipers|"
    r"tire|tires|wheel|wheels|rim|rims|hub|hubs|spoke|spokes|pedal|pedals|"
    r"blade|blades|bit|bits|disc|discs|chain|chains|belt|belts|hose|hoses|valve|valves|"
    r"filter|filters|cartridge|cartridges|toner|drum|tape|ribbon|ink|"
    r"battery|batteries|battery\s+pack|bulb|bulbs|lamp|fuse|fuses|"
    r"seat\s+cover|screen\s+protector|bumper|fender|grille|rack|carrier|"
    r"band|bands|strap|straps|bracelet|buckle|clasp|"
    r"lens|lenses|hood|hoods|cap|caps|eyecup|"
    r"string|strings|pickup|pickups|bridge|bridges|peg|pegs|tuner|tuners|reed|reeds|"
    r"part|parts|replacement|spare|accessory|accessories|attachment|attachments|refill|refills"
    r")\b",
    re.I,
)
_COMPATIBILITY_RELATIONAL_RE = _HOST_COMPAT_NOUN_RE



def parse_user_directives(query: str) -> Tuple[str, Dict[str, bool]]:
    """Split natural inline constraints from delegation/skip/immediate-search directives.

    Example: ``"Walnut finish. You can decide the rest."`` ->
    ``("Walnut finish", {"delegated": True, "skip_optional": True, ...})``.
    """
    text = str(query or "").strip()
    directives = {
        "immediate_search": False,
        "delegated": False,
        "skip_optional": False,
        "flexible": False,
    }
    if not text:
        return "", directives

    clauses = [c.strip() for c in re.split(r"[.!;\n]+|,\s+(?=(?:just|skip|you|decide|choose|show|find|whatever|either|anything|no\s+preference|i'?m\s+flexible))", text) if c.strip()]
    spec_clauses: List[str] = []
    for clause in clauses:
        matched_directive = False
        working = clause
        for key, pat in _DIRECTIVE_PATTERNS:
            if pat.search(working):
                directives[key] = True
                matched_directive = True
                working = pat.sub(" ", working)
        if matched_directive:
            leftover = re.sub(r"\b(?:and|or|then|now|please|the\s+rest|for\s+me)\b", " ", working, flags=re.I)
            leftover = " ".join(re.sub(r"[,:\s]+", " ", leftover).split()).strip()
            # Keep leftover only if it carries real constraint content (>= 2 chars alnum)
            if len(re.sub(r"[^a-zA-Z0-9]", "", leftover)) >= 2:
                spec_clauses.append(leftover)
        else:
            spec_clauses.append(clause)

    if directives["delegated"] or directives["immediate_search"]:
        directives["skip_optional"] = True

    spec_text = ". ".join(spec_clauses).strip()
    return spec_text, directives


def _coerce_price(value: Any) -> Optional[float]:
    """Read a numeric price from common eBay item shapes without inventing a value."""
    if isinstance(value, dict):
        value = value.get("value") or value.get("amount") or value.get("convertedFromValue")
    if value is None:
        return None
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _derive_evidence_budget_options(
    items: Optional[List[Dict[str, Any]]],
    limit: int = 3,
    currency_symbol: Optional[str] = None,
) -> List[str]:
    """Derive budget bands from observed listing prices, never from hardcoded category bands.

    Returns an empty list when there is not enough price evidence, so the caller asks an
    open-ended budget question instead of inventing typical prices.
    """
    prices: List[float] = []
    detected_sym = currency_symbol
    for item in (items or [])[:60]:
        if not isinstance(item, dict):
            continue
        raw = (
            item.get("price")
            or item.get("currentPrice")
            or item.get("itemPrice")
            or (item.get("sellingStatus") or {}).get("currentPrice")
        )
        if not detected_sym:
            curr_code = (
                item.get("currency")
                or (isinstance(raw, dict) and raw.get("currency"))
                or (item.get("price") or {}).get("currency") if isinstance(item.get("price"), dict) else None
            )
            if curr_code:
                c_map = {"USD": "$", "GBP": "£", "EUR": "€", "JPY": "¥", "INR": "₹", "CAD": "$", "AUD": "$", "CNY": "¥"}
                detected_sym = c_map.get(str(curr_code).upper(), "$")
        price = _coerce_price(raw)
        if price is not None:
            prices.append(price)
    if len(prices) < 4:
        return []
    prices.sort()
    curr_sym = detected_sym or "$"

    def _percentile(pct: float) -> float:
        idx = min(len(prices) - 1, max(0, int(round((len(prices) - 1) * pct))))
        return prices[idx]

    # Round to a stable, human-readable step derived from the observed price scale.
    median = _percentile(0.5)
    if median >= 1000:
        step = 250
    elif median >= 300:
        step = 50
    elif median >= 100:
        step = 25
    elif median >= 40:
        step = 10
    else:
        step = 5
    options: List[str] = []
    for pct in (0.5, 0.75, 0.9):
        val = int(((int(_percentile(pct)) + step - 1) // step) * step)
        label = f"Under {curr_sym}{val:,}"
        if label not in options:
            options.append(label)
    return options[:limit]


def _alnum_key(value: Any) -> str:
    """Lowercase alphanumeric-only comparison key (e.g. 'Wi-Fi' -> 'wifi')."""
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _value_implied_by_product(value: Any, product_norm: str) -> bool:
    """Return True when an attribute value is already contained in the product phrase.

    Category/taxonomy resolution often derives filters that merely restate the product
    noun (e.g. ``Connectivity=Wi-Fi`` for ``Wi-Fi router``). Those are not independent
    user requirements and must never satisfy the "user gave a functional signal" gate.
    """
    if not product_norm:
        return False


    vals = value if isinstance(value, (list, tuple, set)) else [value]
    normed = [_alnum_key(v) for v in vals if str(v).strip()]
    normed = [n for n in normed if n]
    return bool(normed) and all(n in product_norm or product_norm in n for n in normed)


def _normalize_key(name: str) -> str:
    """Canonical snake_case slot key for attribute deduplication across all 10,000+ eBay categories."""
    raw = str(name or "").strip().lower()
    mapping = {
        "brand": "brand",
        "make": "compatibility",
        "compatible brand": "compatibility",
        "compatible model": "compatibility",
        "compatible make": "compatibility",
        "compatible year": "compatibility",
        "compatible vehicle": "compatibility",
        "vehicle compatibility": "compatibility",
        "socket": "compatibility",
        "lens fitting": "compatibility",
        "mount": "compatibility",
        "fitment type": "compatibility",
        "ram size": "ram",
        "ram": "ram",
        "memory": "ram",
        "ssd capacity": "storage",
        "storage capacity": "storage",
        "hard drive capacity": "storage",
        "processor": "processor",
        "cpu": "processor",
        "gpu": "gpu",
        "graphics processing type": "gpu",
        "screen size": "screen_size",
        "display size": "screen_size",
        "resolution": "resolution",
        "maximum resolution": "resolution",
        "refresh rate": "refresh_rate",
        "panel type": "panel_type",
        "display type": "panel_type",
        "size": "size",
        "shoe size": "size",
        "shoe width": "shoe_width",
        "clothing size": "size",
        "apparel size": "size",
        "ring size": "size",
        "waist size": "size",
        "chest size": "size",
        "inseam": "size",
        "gauge": "size",
        "placement on vehicle": "placement",
        "room": "placement",
        "department": "department",
        "gender": "department",
        "color": "finish",
        "colour": "finish",
        "body color": "finish",
        "frame color": "finish",
        "finish": "finish",
        "material": "material",
        "frame material": "material",
        "condition": "condition",
        "item condition": "condition",
        "type": "product_subtype",
        "style": "product_subtype",
        "sub-type": "product_subtype",
        "subtype": "product_subtype",
        "most suitable for": "use_case",
        "intended use": "use_case",
        "use case": "use_case",
        "mounting type": "mounting_type",
        "mounting location": "mounting_type",
        "connectivity": "connectivity",
        "voltage": "voltage",
        "power source": "power_source",
        "capacity": "capacity",
        "features": "features",
        "ergonomics": "ergonomics",
        "handedness": "handedness",
        "platform": "platform",
        "dimensions": "dimensions",
        "formulation": "formulation",
        "scent": "scent",
        "flavor": "flavor",
        "flavour": "flavor",
        "mpn": "mpn",
        "gtin": "gtin",
        "upc": "upc",
        "ean": "ean",
        "isbn": "isbn",
        "epid": "epid",
        "part number": "mpn",
        "manufacturer part number": "mpn",
    }
    if raw in mapping:
        return mapping[raw]

    # Universal semantic suffix and pattern rules across any domain
    if re.search(r"\b(?:material|fabric|leather|upholstery|textile|composition)\b", raw):
        return "material"
    # Quarantine physical dimensions/measurements/height/width/depth to dimensions (never size)
    if re.search(r"\b(?:dimensions?|measurements?|width|height|length|depth|thickness|diameter)\b", raw):
        return "dimensions"
    # Reserve size strictly for apparel/wearables/fit scales
    if re.search(r"\b(?:size|sizing|shoe\s+size|clothing\s+size|gauge|inseam|waist|chest|bed\s+size|mattress\s+size|tire\s+size|wheel\s+size)\b", raw):
        return "size"
    if re.search(r"\b(?:color|colour|shade|finish|tone|stain|sheen|coating)\b", raw):
        return "finish"
    if re.search(r"\b(?:compatibility|compatible|fits|fitment|socket|mount|mounts|fitting)\b", raw):
        return "compatibility"
    if re.search(r"\b(?:intended\s+use|use\s*case|suitable\s+for|purpose|activity|application)\b", raw):
        return "use_case"
    if re.search(r"\b(?:style|subtype|sub-type|model\s+type|classification|body\s+type)\b", raw) or (
        raw.endswith(" type") and raw not in {"power source type", "battery type", "connector type", "panel type", "display type", "mount type", "mounting type"}
    ):
        return "product_subtype"
    if re.search(r"\b(?:feature|features|functions?|capabilities|configuration)\b", raw):
        return "features"
    if re.search(r"\b(?:capacity|volume|wattage|amperage|amphours|tonnage)\b", raw):
        return "capacity"
    if re.search(r"\b(?:scent|fragrance|aroma)\b", raw):
        return "scent"
    if re.search(r"\b(?:flavor|flavour|taste)\b", raw):
        return "flavor"

    return re.sub(r"[^a-z0-9]+", "_", raw).strip("_")


def _extract_item_evidence_aspects(
    items: List[Dict[str, Any]],
    unexplored_aspects: Optional[List[Dict[str, Any]]] = None,
    search_evidence: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, List[str]], bool]:
    """Collect observed attribute values and cluster diversity from listing evidence."""
    observed: Dict[str, List[str]] = {}

    def _add(k: str, v: str) -> None:
        if not k or not v:
            return
        k_norm = k.strip()
        val_clean = str(v).strip()
        if not val_clean or val_clean.lower() in {"does not apply", "not applicable", "n/a", "unbranded"}:
            return
        bucket = observed.setdefault(k_norm, [])
        if val_clean not in bucket and len(bucket) < 8:
            bucket.append(val_clean)

    for ua in unexplored_aspects or []:
        if not isinstance(ua, dict):
            continue
        aname = str(ua.get("aspect_name") or "").strip()
        for sv in ua.get("sample_values") or []:
            _add(aname, str(sv))

    ev = search_evidence or {}
    for b in ev.get("popular_brands") or []:
        _add("Brand", str(b))
    for k, vals in (ev.get("aspects") or {}).items():
        if isinstance(vals, (list, tuple, set)):
            for v in vals:
                _add(str(k), str(v))

    for it in (items or [])[:15]:
        if not isinstance(it, dict):
            continue
        for src in (it.get("localizedAspects"), it.get("aspects")):
            if isinstance(src, dict):
                for ak, av in src.items():
                    if isinstance(av, list):
                        for item_v in av:
                            _add(str(ak), str(item_v))
                    else:
                        _add(str(ak), str(av))
            elif isinstance(src, list):
                for entry in src:
                    if isinstance(entry, dict):
                        _add(str(entry.get("name") or ""), str(entry.get("value") or ""))

    clusters = ev.get("category_clusters") or []
    distinct_clusters = [c for c in clusters if isinstance(c, dict) and c.get("match_count", 0) > 0]
    has_cluster_ambiguity = len(distinct_clusters) >= 2
    return observed, has_cluster_ambiguity


@dataclass
class DiscoveredAttribute:
    """Represents a dynamically discovered product attribute with explicit provenance."""

    key: str
    label: str
    tier: AttributeTier
    provenance: AttributeProvenance
    verified_by_taxonomy: bool
    reason: str
    impact_score: float = 0.5
    known_value: Any = None
    state: str = "missing"
    options: List[str] = field(default_factory=list)
    taxonomy_aspect_name: Optional[str] = None
    pair_group: Optional[str] = None
    aspect_required: bool = False
    cardinality: Optional[str] = None
    data_type: Optional[str] = None
    advanced_data_type: Optional[str] = None
    aspect_mode: Optional[str] = None
    aspect_usage: Optional[str] = None
    variation_enabled: bool = False
    value_constraints: List[Dict[str, Any]] = field(default_factory=list)
    category: AttributeCategory = AttributeCategory.PRODUCT_FACT
    evidence_source: Optional[EvidenceSource] = None
    decision_relevance: Optional[DecisionRelevance] = None

    def get_evidence_source(self) -> EvidenceSource:
        if self.evidence_source:
            return self.evidence_source
        if self.provenance == AttributeProvenance.USER_INTENT or self.category == AttributeCategory.CRITICAL_PERSONAL_FACT:
            return EvidenceSource.USER_EXPLICIT
        if self.provenance == AttributeProvenance.ITEM_EVIDENCE:
            return EvidenceSource.LISTING_EVIDENCE
        if self.provenance == AttributeProvenance.VERIFIED_TAXONOMY:
            return EvidenceSource.TAXONOMY_DEFAULT
        if self.category == AttributeCategory.PRODUCT_FACT:
            return EvidenceSource.LISTING_EVIDENCE
        return EvidenceSource.TAXONOMY_DEFAULT

    def get_decision_relevance(self) -> DecisionRelevance:
        if self.decision_relevance:
            return self.decision_relevance
        if self.tier == AttributeTier.IRRELEVANT or self.category == AttributeCategory.UNVERIFIABLE:
            return DecisionRelevance.NOISE_IRRELEVANT
        if self.category == AttributeCategory.CRITICAL_PERSONAL_FACT or self.tier == AttributeTier.ESSENTIAL:
            return DecisionRelevance.CRITICAL_FITMENT_SAFETY
        if self.key in {"dimensions", "item_width", "item_height", "item_length", "item_depth", "cutting_width"} and self.pair_group == "physical_fit":
            return DecisionRelevance.CRITICAL_FITMENT_SAFETY
        if self.tier == AttributeTier.HIGH_VALUE:
            return DecisionRelevance.HIGH_UTILITY
        return DecisionRelevance.OPTIONAL_PREFERENCE

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "tier": self.tier.value,
            "category": self.category.value,
            "evidence_source": self.get_evidence_source().value,
            "decision_relevance": self.get_decision_relevance().value,
            "provenance": self.provenance.value,
            "verified_by_taxonomy": self.verified_by_taxonomy,
            "reason": self.reason,
            "impact_score": round(self.impact_score, 3),
            "known_value": self.known_value,
            "state": self.state,
            "options": list(self.options),
            "taxonomy_aspect_name": self.taxonomy_aspect_name,
            "pair_group": self.pair_group,
            "aspect_required": self.aspect_required,
            "cardinality": self.cardinality,
            "data_type": self.data_type,
            "advanced_data_type": self.advanced_data_type,
            "aspect_mode": self.aspect_mode,
            "aspect_usage": self.aspect_usage,
            "variation_enabled": self.variation_enabled,
            "value_constraints": list(self.value_constraints),
        }


@dataclass
class InterviewQuestion:
    """Single focused (optionally 2-related-preference) question for the current turn."""

    primary_key: str
    grouped_keys: List[str]
    question_text: str
    tier: AttributeTier
    provenance: AttributeProvenance
    verified_by_taxonomy: bool
    suggested_chips: List[str] = field(default_factory=list)
    pending_slot: Dict[str, Any] = field(default_factory=dict)
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "primary_key": self.primary_key,
            "grouped_keys": list(self.grouped_keys),
            "question_text": self.question_text,
            "tier": self.tier.value,
            "provenance": self.provenance.value,
            "verified_by_taxonomy": self.verified_by_taxonomy,
            "suggested_chips": list(self.suggested_chips),
            "pending_slot": dict(self.pending_slot),
            "reason": self.reason,
        }


@dataclass
class SearchReadinessDecision:
    """Category-independent readiness decision and explanation across 3 separate decision boundaries."""

    outcome: SearchReadinessOutcome
    search_allowed: bool
    legacy_action: str
    reason: str
    confidence: float
    discovered_attributes: List[DiscoveredAttribute] = field(default_factory=list)
    missing_essential: List[str] = field(default_factory=list)
    missing_high_value: List[str] = field(default_factory=list)
    missing_optional: List[str] = field(default_factory=list)
    unknown_preserved: List[str] = field(default_factory=list)
    asked_keys: List[str] = field(default_factory=list)
    known_requirements: Dict[str, Any] = field(default_factory=dict)
    next_question: Optional[InterviewQuestion] = None
    uncertainty_disclosure: Optional[str] = None
    user_directives: Dict[str, bool] = field(default_factory=dict)
    interview_needed: bool = True
    recommendation_allowed: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "search_allowed": self.search_allowed,
            "interview_needed": self.interview_needed,
            "recommendation_allowed": self.recommendation_allowed,
            "legacy_action": self.legacy_action,
            "reason": self.reason,
            "confidence": round(self.confidence, 3),
            "discovered_attributes": [a.to_dict() for a in self.discovered_attributes],
            "missing_essential": list(self.missing_essential),
            "missing_high_value": list(self.missing_high_value),
            "missing_optional": list(self.missing_optional),
            "unknown_preserved": list(self.unknown_preserved),
            "asked_keys": list(self.asked_keys),
            "known_requirements": dict(self.known_requirements),
            "next_question": self.next_question.to_dict() if self.next_question else None,
            "uncertainty_disclosure": self.uncertainty_disclosure,
            "user_directives": dict(self.user_directives),
        }


@dataclass
class InterviewReadinessDecision:
    """Decoupled interview readiness evaluation."""

    outcome: InterviewOutcome
    interview_needed: bool
    reason: str
    confidence: float
    next_question: Optional[InterviewQuestion] = None
    missing_essential: List[str] = field(default_factory=list)
    missing_high_value: List[str] = field(default_factory=list)
    missing_optional: List[str] = field(default_factory=list)
    asked_keys: List[str] = field(default_factory=list)
    discovered_attributes: List[DiscoveredAttribute] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "interview_needed": self.interview_needed,
            "reason": self.reason,
            "confidence": round(self.confidence, 3),
            "next_question": self.next_question.to_dict() if self.next_question else None,
            "missing_essential": list(self.missing_essential),
            "missing_high_value": list(self.missing_high_value),
            "missing_optional": list(self.missing_optional),
            "asked_keys": list(self.asked_keys),
        }


@dataclass
class SearchGateDecision:
    """Decoupled search readiness evaluation."""

    outcome: SearchOutcome
    search_allowed: bool
    reason: str
    confidence: float
    query: str = ""
    is_preliminary: bool = False
    defer_reason: Optional[str] = None
    uncertainty_disclosure: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "search_allowed": self.search_allowed,
            "reason": self.reason,
            "confidence": round(self.confidence, 3),
            "query": self.query,
            "is_preliminary": self.is_preliminary,
            "defer_reason": self.defer_reason,
            "uncertainty_disclosure": self.uncertainty_disclosure,
        }


@dataclass
class RecommendationReadinessDecision:
    """Decoupled candidate-evidence recommendation readiness evaluation."""

    outcome: RecommendationOutcome
    recommendation_allowed: bool
    reason: str
    confidence: float
    candidate_scorecards: List[Dict[str, Any]] = field(default_factory=list)
    fully_verified_candidates: List[Dict[str, Any]] = field(default_factory=list)
    tentative_candidates: List[Dict[str, Any]] = field(default_factory=list)
    rejected_candidates: List[Dict[str, Any]] = field(default_factory=list)
    top_candidate: Optional[Dict[str, Any]] = None
    uncertainty_disclosure: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "recommendation_allowed": self.recommendation_allowed,
            "reason": self.reason,
            "confidence": round(self.confidence, 3),
            "fully_verified_count": len(self.fully_verified_candidates),
            "tentative_count": len(self.tentative_candidates),
            "rejected_count": len(self.rejected_candidates),
            "top_candidate_id": str(self.top_candidate.get("itemId") or self.top_candidate.get("id")) if self.top_candidate else None,
            "uncertainty_disclosure": self.uncertainty_disclosure,
        }


@dataclass
class SufficiencyResult:
    """Two-gate sufficiency result separating initial search execution from recommendation readiness."""
    can_search: bool                          # Gate A: Can initial eBay search start?
    can_refine: bool                          # Gate B1: Can active search be refined with new constraints?
    can_recommend: bool                       # Gate B2: Is specification complete enough to recommend/shortlist?
    missing_critical_requirements: List[str] = field(default_factory=list)
    next_best_question: Optional[str] = None
    confidence: float = 0.90


class DynamicAttributeDiscoverer:
    """Discovers and classifies relevant attributes across all 5 Phase 3 sources."""

    @classmethod
    def extract_turn_context(
        cls,
        query: str,
        active_state: Optional[Dict[str, Any]] = None,
        constraints: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Extract merged product objective, structured constraints, and directives without fabricating defaults."""
        from backend.conversation.task_resolver import TaskResolver

        st = active_state or {}
        c = constraints or {}
        spec_text, directives = parse_user_directives(query)
        q_norm = spec_text or str(query or "").strip()
        q_low = q_norm.lower()

        prior_specs = dict(st.get("known_preferences") or {})
        existing_product = str(
            st.get("product")
            or st.get("product_category")
            or st.get("search_query")
            or c.get("product")
            or c.get("product_category")
            or c.get("search_query")
            or ""
        ).strip()
        is_cont = bool(existing_product)
        simple = TaskResolver._extract_simple_specs(q_norm, is_continuation=is_cont, active_task=st) if q_norm else {}
        full_simple = TaskResolver._extract_simple_specs(query, is_continuation=is_cont, active_task=st) if query and query != q_norm else {}
        for k, v in full_simple.items():
            if k not in simple or not simple[k]:
                simple[k] = v

        bval, bmin, bmax = TaskResolver._extract_budget_details(q_norm or query)
        if bval is None:
            bval = c.get("price_max") or st.get("price_max") or prior_specs.get("budget")
        if bmin is None:
            bmin = c.get("price_min") or st.get("price_min")
        if bmax is None:
            bmax = bval

        # Also leverage deterministic ConstraintParser extraction (<0.5ms) so taxonomy aspects
        # (Department, Size, Voltage, Color, Material, Brand, Model, Resolution, etc.) stay synchronized.
        det_parsed: Dict[str, Any] = {}
        if q_norm:
            try:
                from artemis.ai.constraint_parser import constraint_parser

                det_parsed = constraint_parser._deterministic_fallback(q_norm)
            except Exception:
                det_parsed = {}

        if bval is None and det_parsed.get("price_max") is not None:
            bval = det_parsed.get("price_max")
            bmax = bval
        if bmin is None and det_parsed.get("price_min") is not None:
            bmin = det_parsed.get("price_min")

        aspects: Dict[str, List[str]] = {}
        for src in (st.get("aspect_filters"), c.get("aspect_filters"), det_parsed.get("aspect_filters")):
            if isinstance(src, dict):
                for ak, av in src.items():
                    if av:
                        raw_vals = list(av) if isinstance(av, (list, tuple)) else [str(av)]
                        clean_vals = [str(v) for v in raw_vals if v is not None and str(v).strip() and not is_delegation_value(v)]
                        if clean_vals:
                            aspects[ak] = clean_vals

        req_merged: Dict[str, Any] = {}
        for src in (st.get("requirements"), prior_specs):
            if isinstance(src, dict):
                for rk, rv in src.items():
                    if rv is not None and rv != "" and rv != []:
                        req_merged[rk] = rv
        for direct_k in ("product", "material", "ergonomics", "finish", "color", "compatibility", "size", "department", "power_source", "voltage", "brand", "model", "portability", "placement"):
            if st.get(direct_k) not in (None, "", [], {}) and direct_k not in req_merged:
                req_merged[direct_k] = st[direct_k]
        for rk, rv in simple.items():
            if rv is not None and rv != "" and rv != []:
                if rk == "product" and is_cont:
                    continue
                if rk == "ergonomics" and isinstance(req_merged.get("ergonomics"), list) and isinstance(rv, list):
                    req_merged["ergonomics"] = list(dict.fromkeys(req_merged["ergonomics"] + rv))
                elif rk == "features" and isinstance(req_merged.get("features"), list) and isinstance(rv, list):
                    req_merged["features"] = list(dict.fromkeys(req_merged["features"] + rv))
                else:
                    req_merged[rk] = rv

        # Delegation control intents ("You decide", "Choose for me", "Up to you") are user
        # choices to defer optional preferences. They are NEVER brands / products / hard constraints.
        if is_delegation_value(req_merged.get("brand")):
            req_merged.pop("brand", None)
        if is_delegation_value(req_merged.get("intended_use")) or is_delegation_value(req_merged.get("use_case")):
            req_merged.pop("intended_use", None)
            req_merged.pop("use_case", None)

        # Portability extraction (lightweight / portable)
        if not req_merged.get("portability"):
            if re.search(r"\b(lightweight|ultraportable|thin\s+and\s+light)\b", q_low):
                req_merged["portability"] = "lightweight"
            elif re.search(r"\b(portable|compact)\b", q_low):
                req_merged["portability"] = "portable"

        # Universal relational compatibility extraction (year+make+model or explicit 'for / compatible with / fits <target>')
        m_yr_target = re.search(
            r"\b(?:for|compatible\s+with|fits)?\s*(?:my\s+)?((?:19|20)\d{2})\s+([a-z0-9\-]+)(?:\s+([a-z0-9\-]+))?\b",
            q_low,
        )
        if m_yr_target and not req_merged.get("compatibility"):
            yr, mk, mdl = m_yr_target.group(1), m_yr_target.group(2), m_yr_target.group(3) or ""
            if mk not in {"under", "below", "over", "around", "about", "in", "with", "and", "or"}:
                req_merged["compatibility"] = f"{yr} {mk.title()} {mdl.title()}".strip()
        if not req_merged.get("compatibility"):
            rel_m = re.search(
                r"\b(?:for|compatible\s+with|fits)\s+(?:my\s+|a\s+|an\s+)?([a-z0-9][a-z0-9\s\-\./]{1,35}?)(?=\s+(?:under|below|over|around|\$|\d+\s*dollars?|in\s+(?:new|used|refurbished))|[,.;!?]|$)",
                q_low,
            )
            if rel_m:
                cand_target = rel_m.group(1).strip()
                if not re.search(
                    r"\b(?:office|work|working|study|studying|school|university|college|gaming|home|bedroom|living\s+room|kitchen|kids|men|women|travel|daily|everyday|family|people|programming|coding|video\s+editing)\b",
                    cand_target,
                ):
                    req_merged["compatibility"] = cand_target.title()
        if not req_merged.get("compatibility") and req_merged.get("brand") and (req_merged.get("model") or req_merged.get("product_family")):
            if _COMPATIBILITY_RELATIONAL_RE.search(q_low):
                v_model = req_merged.get("model") or req_merged.get("product_family")
                req_merged["compatibility"] = f"{req_merged['brand']} {v_model}".strip()

        # Household size / capacity cue
        m_family = re.search(r"\b(?:for\s+(?:a\s+)?)?(?:family\s+of\s+(\w+|\d+)|(\d+)\s+people|large\s+family)\b", q_low)
        if m_family:
            fam_size = m_family.group(1) or m_family.group(2) or "large"
            req_merged["use_case"] = f"family of {fam_size}"
            req_merged["capacity"] = "Large Capacity"

        # Universal ergonomic, power, resistance, dimension, and finish extraction
        erg_hits = [(m.group(1) if m.lastindex else m.group(0)).lower() for m in _ERGONOMIC_SIGNAL_RE.finditer(q_low)]
        if erg_hits:
            existing_erg = list(req_merged.get("ergonomics") or [])
            for h in erg_hits:
                norm_h = "cushioning" if h.startswith("cushion") or h == "padded" or h == "padding" else (
                    "armrests" if "arm" in h else (
                        "lumbar support" if "lumbar" in h else h
                    )
                )
                if norm_h not in existing_erg:
                    existing_erg.append(norm_h)
            req_merged["ergonomics"] = existing_erg

        if re.search(r"\b(?:cordless|corded|battery[\s\-]*powered|rechargeable)\b", q_low) or re.search(r"\b\d+(?:\.\d+)?\s*v(?:olt|olts)?\b", q_low):
            req_merged.setdefault("power_source", "Corded" if "corded" in q_low else "Cordless")
        if re.search(r"\b(magnetic|air|water|hydraulic|friction)\s+resistance\b", q_low):
            req_merged.setdefault("features", []).append("Resistance Control")

        dim_m = re.search(r"\b(\d+(?:\.\d+)?\s*(?:x|by|\*)\s*\d+(?:\.\d+)?(?:\s*(?:in|inch|inches|cm|mm|ft|feet|\"))?)\b", q_low)
        if dim_m and not req_merged.get("dimensions"):
            req_merged["dimensions"] = dim_m.group(1).strip()

        finish_m = _FINISH_TONE_RE.search(q_low)
        if finish_m:
            fin_val = (finish_m.group(1) if finish_m.lastindex else finish_m.group(0)).strip().title()
            if re.search(r"\b(?:walnut|oak|mahogany|cherry|maple|birch|teak|espresso|ash|pine|bamboo|stain|finish)\b", q_low):
                req_merged["finish"] = fin_val
                aspects.setdefault("Color", [fin_val])
            elif "color" not in req_merged:
                req_merged["color"] = fin_val
                aspects.setdefault("Color", [fin_val])

        # Intended use preservation & extraction
        intended_use = (
            req_merged.get("intended_use")
            or req_merged.get("use_case")
            or c.get("usage_context")
            or st.get("usage_context")
            or st.get("intended_use")
            or det_parsed.get("usage_context")
        )
        if not intended_use:
            sq = str(st.get("search_query") or c.get("search_query") or st.get("product_category") or c.get("product_category") or "").strip()
            if sq:
                from backend.conversation.task_resolver import TaskResolver
                sq_specs = TaskResolver._extract_simple_specs(sq)
                intended_use = sq_specs.get("intended_use") or sq_specs.get("use_case")
        if not intended_use:
            intended_use = req_merged.get("use_case") or req_merged.get("intended_use")

        # Merge already-known preferences (rooms, device count, coverage, style, etc.)
        from backend.conversation.preference_discovery import PreferenceDiscoveryEngine

        inferred_known = PreferenceDiscoveryEngine.extract_known_preferences(q_norm, c, st)
        for ik, iv in inferred_known.items():
            if ik not in req_merged and iv is not None and not isinstance(iv, bool):
                req_merged[ik] = iv
        if not intended_use:
            sq = str(st.get("search_query") or c.get("search_query") or st.get("product_category") or c.get("product_category") or "").strip()
            if sq:
                from backend.conversation.task_resolver import TaskResolver
                sq_specs = TaskResolver._extract_simple_specs(sq)
                intended_use = sq_specs.get("intended_use") or sq_specs.get("use_case")
        if not intended_use:
            intended_use = req_merged.get("use_case") or req_merged.get("intended_use")

        # Product identity resolution
        product_name = (
            req_merged.get("product")
            or c.get("product_category")
            or st.get("product_category")
            or st.get("search_query")
            or c.get("search_query")
        )
        if not product_name and q_norm:
            exclusions, safe_txt = TaskResolver._extract_exclusions_and_mask(q_norm)
            obj = TaskResolver._extract_product_objective(q_norm, safe_txt)
            product_name = obj.get("core_product") or obj.get("product") or st.get("pending_category")

        search_query = str(
            st.get("search_query")
            or c.get("search_query")
            or product_name
            or st.get("pending_category")
            or ""
        ).strip()

        # Dynamic taxonomy-grounded subtype & aspect extraction for the active category
        subtype = req_merged.get("product_subtype") or st.get("product_subtype")
        subtype_resolved = bool(req_merged.get("subtype_resolved") or st.get("subtype_resolved"))
        if subtype_resolved and subtype in (None, "", "unresolved"):
            subtype = str(product_name or search_query or "resolved").strip().lower()
            req_merged["product_subtype"] = subtype
            req_merged["subtype_resolved"] = True
        active_cat_id = st.get("category_id") or c.get("category_id") or st.get("resolved_category_id")
        if not active_cat_id and (product_name or search_query):
            try:
                from backend.ebay.category_resolver import CategoryResolver

                active_cat_id, _, _ = CategoryResolver.resolve_category_sync(str(product_name or search_query))
            except Exception:
                active_cat_id = None

        if active_cat_id and q_low:
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery
                from backend.ebay.taxonomy_client import TaxonomyClient

                raw_cat_aspects = (
                    TaxonomyClient.get_aspects_sync(str(active_cat_id))
                    or AspectDiscovery._load_cached_raw_aspects(str(active_cat_id))
                    or []
                )
                for asp in raw_cat_aspects:
                    if not isinstance(asp, dict):
                        continue
                    a_name = str(asp.get("localizedAspectName") or "").strip()
                    a_key = _normalize_key(a_name)
                    is_subtype_aspect = a_key in ("product_subtype", "subtype", "type", "style", "sub_type")
                    p_clean = str(product_name or "").strip().lower()
                    for v_obj in asp.get("aspectValues") or []:
                        v_str = str(v_obj.get("localizedValue") if isinstance(v_obj, dict) else v_obj or "").strip()
                        if not v_str or len(v_str) < 2:
                            continue
                        v_low = v_str.lower()
                        v_base = re.sub(r"\b" + re.escape(p_clean) + r"s?\b", "", v_low).strip() if p_clean else ""
                        if is_subtype_aspect and (v_low in p_clean or (v_base and v_base in p_clean)):
                            continue
                        matches_val = (
                            re.search(r"\b" + re.escape(v_low) + r"\b", q_low)
                            or (v_base and len(v_base) > 2 and re.search(r"\b" + re.escape(v_base) + r"\b", q_low))
                        )
                        if matches_val:
                            if a_key == "brand" and (
                                v_low in TaskResolver.COLOR_KEYWORDS
                                or v_low in TaskResolver.MATERIAL_KEYWORDS
                                or v_low in TaskResolver.FEATURE_KEYWORDS
                                or bool(re.search(rf"\b{re.escape(v_low)}\s+(?:office|software|suite|app|tools|application|service)\b", q_low))
                                or bool(re.search(rf"\b(?:using|with)\s+{re.escape(v_low)}\b", q_low))
                            ):
                                continue
                            if is_subtype_aspect:
                                if v_low != p_clean:
                                    subtype = v_str
                                    subtype_resolved = True
                                    req_merged["product_subtype"] = v_str
                                    req_merged["subtype_resolved"] = True
                                    aspects.setdefault(a_name, [v_str])
                                    break
                            else:
                                if a_key not in req_merged:
                                    req_merged[a_key] = v_str
                                aspects.setdefault(a_name, [v_str])
                                break
            except Exception:
                pass

        # Universal context-driven subtype resolution when buyer provides posture/workspace context + ergonomic preferences
        if (
            not subtype_resolved
            and product_name
            and ((intended_use and _WORK_POSTURE_CONTEXT_RE.search(str(intended_use))) or _WORK_POSTURE_CONTEXT_RE.search(q_low))
            and (req_merged.get("ergonomics") or erg_hits)
        ):
            p_base = str(product_name).strip().lower()
            use_match = _WORK_POSTURE_CONTEXT_RE.search(str(intended_use or q_low))
            mod_tok = use_match.group(0).lower() if use_match else "ergonomic"
            if mod_tok in {"work", "working", "desk", "study", "studying"}:
                mod_tok = "office"
            subtype = f"{mod_tok} {p_base}" if mod_tok not in p_base else p_base
            subtype_resolved = True
            req_merged["product_subtype"] = subtype
            req_merged["subtype_resolved"] = True

        # Propagate answered taxonomy aspect keys into canonical slot keys
        canonical_known: Dict[str, Any] = dict(req_merged)
        for ak, av in aspects.items():
            ck = _normalize_key(ak)
            canonical_known.setdefault(ck, av[0] if isinstance(av, list) and len(av) == 1 else av)
        for ast_k, ast_v in cls._extract_ast_attributes(st.get("filter_ast") or c.get("filter_ast")).items():
            canonical_known.setdefault(_normalize_key(ast_k), ast_v)

        if bval is not None:
            canonical_known["budget"] = float(bval)
        if intended_use:
            canonical_known["use_case"] = intended_use
            canonical_known["intended_use"] = intended_use
        conds = (
            c.get("conditions")
            or st.get("conditions")
            or det_parsed.get("conditions")
            or req_merged.get("conditions")
            or req_merged.get("condition")
        )
        if not conds and re.search(r"(?<!like\s)(?<!near\s)\bnew\b", q_low) and not re.search(r"\b(?:not|no|exclude)\s+new\b", q_low):
            conds = ["New"]
        if conds:
            canonical_known["condition"] = conds
        raw_brand = st.get("brand") or c.get("brand") or det_parsed.get("brand")
        if raw_brand and not is_delegation_value(raw_brand):
            canonical_known["brand"] = raw_brand
        elif is_delegation_value(canonical_known.get("brand")):
            canonical_known.pop("brand", None)

        # Handle explicit answer / skip / delegation for currently pending_slot
        pref_states = dict(st.get("preference_states") or {})
        pending_slot = st.get("pending_slot") or {}
        if isinstance(pending_slot, dict) and pending_slot:
            p_field = _normalize_key(str(pending_slot.get("field") or pending_slot.get("aspect_name") or ""))
            p_group = [ _normalize_key(str(g)) for g in (pending_slot.get("grouped_fields") or []) ]
            if directives["delegated"] or directives["flexible"]:
                target_state = "delegated" if directives["delegated"] else "flexible"
                for gk in ([p_field] if p_field else []) + p_group:
                    if gk and gk not in canonical_known:
                        pref_states[gk] = target_state
            elif directives["skip_optional"] and not directives["immediate_search"]:
                target_state = "declined"
                for gk in ([p_field] if p_field else []) + p_group:
                    if gk and gk not in canonical_known:
                        pref_states[gk] = target_state
            else:
                offered = list(pending_slot.get("offered_options") or [])
                matched_val = match_offered_option(query, offered) if offered else None
                if not matched_val and p_field:
                    if p_field in ("size", "volume") and re.search(r"\b(?:jumbo|large|small|medium|\d+\s*(?:oz|ml|fl\s*oz|g|kg)|size\s*[a-z0-9.]+)\b", q_low):
                        matched_val = query.strip()
                    elif p_field in ("material", "finish") and re.search(r"\b(?:wood|leather|mesh|metal|fabric|plastic|steel|walnut|oak)\b", q_low):
                        matched_val = query.strip()
                    elif p_field not in {"product_subtype", "subtype"} and canonical_known.get(p_field) not in (None, "", [], {}, "unresolved"):
                        matched_val = canonical_known[p_field]
                if matched_val and p_field:
                    pref_states[p_field] = "answered"
                    canonical_known[p_field] = matched_val
                    req_merged[p_field] = matched_val
                    if st.get("buyer_delegated"):
                        st["buyer_delegated"] = False
                    asp_name = pending_slot.get("aspect_name") or p_field.title()
                    aspects.setdefault(asp_name, [matched_val])
                    if p_field in {"product_subtype", "subtype", "type", "style"}:
                        subtype = matched_val
                        subtype_resolved = True
                        req_merged["product_subtype"] = matched_val
                        req_merged["subtype_resolved"] = True

        return {
            "raw_query": str(query or ""),
            "spec_text": q_norm,
            "directives": directives,
            "product": product_name or "",
            "search_query": search_query,
            "intended_use": intended_use,
            "product_subtype": subtype,
            "subtype_resolved": subtype_resolved,
            "budget": bval,
            "budget_min": bmin,
            "budget_max": bmax,
            "known": canonical_known,
            "aspects": aspects,
            "preference_states": pref_states,
            "category_id": st.get("category_id") or c.get("category_id") or st.get("resolved_category_id"),
            "category_name": st.get("resolved_category_name") or c.get("category_name"),
            "asked_keys": list(st.get("asked_interview_keys") or []),
            "asked_optional_count": int(st.get("asked_optional_count") or 0),
        }

    @staticmethod
    def _extract_ast_attributes(ast_data: Any) -> Dict[str, Any]:
        """Extract attribute names/values already constrained in Universal Filter AST."""
        out: Dict[str, Any] = {}
        if not isinstance(ast_data, dict):
            return out
        node_type = ast_data.get("node_type") or ast_data.get("type")
        if node_type in {"attribute", "range", "set", "boolean"}:
            attr = ast_data.get("attribute") or ast_data.get("field")
            val = ast_data.get("value") if ast_data.get("value") is not None else ast_data.get("values")
            if attr and val is not None:
                out[str(attr)] = val
        for child_key in ("children", "clauses", "nodes"):
            for ch in ast_data.get(child_key) or []:
                out.update(DynamicAttributeDiscoverer._extract_ast_attributes(ch))
        if ast_data.get("child"):
            out.update(DynamicAttributeDiscoverer._extract_ast_attributes(ast_data["child"]))
        return out

    @classmethod
    def _classify_taxonomy_aspect(
        cls,
        aspect: Dict[str, Any],
        product_low: str,
        category_low: str,
        intended_use_low: str,
        has_host_compat_need: bool,
        is_wearable: bool,
        subtype_unresolved: bool,
        user_explicit_asked: bool = False,
    ) -> Tuple[AttributeTier, AttributeCategory, float, Optional[str], str]:
        """Classify a single verified eBay taxonomy aspect using universal schema constraints and semantic roles."""
        loc_name = str(aspect.get("localizedAspectName") or "").strip()
        low = loc_name.lower()
        key = _normalize_key(loc_name)
        constraint = aspect.get("aspectConstraint") or {}
        if not isinstance(constraint, dict):
            constraint = {}
        usage = str(constraint.get("aspectUsage") or "OPTIONAL").upper()
        is_required = bool(constraint.get("aspectRequired"))
        is_variation = bool(constraint.get("aspectEnabledForVariations"))
        mode = str(constraint.get("aspectMode") or "FREE_TEXT").upper()
        has_structured_values = len(aspect.get("aspectValues") or []) >= 2

        if not user_explicit_asked and is_taxonomy_noise_aspect(low, category_or_product=product_low or category_low):
            return AttributeTier.IRRELEVANT, AttributeCategory.UNVERIFIABLE, 0.0, None, "Seller/catalog metadata noise excluded from buyer questions"

        if key in {"mpn", "gtin", "upc", "ean", "isbn", "fcc_id", "fcc"}:
            if user_explicit_asked:
                return AttributeTier.ESSENTIAL, AttributeCategory.PRODUCT_FACT, 0.98, "product_identifier", "User explicitly specified product identifier requirement"
            return AttributeTier.IRRELEVANT, AttributeCategory.UNVERIFIABLE, 0.0, None, "Catalog identifier not solicited from buyer without explicit request"

        if key == "compatibility" or "compatible" in low or low in {"make", "vehicle compatibility", "socket", "lens mount"}:
            if has_host_compat_need or is_required:
                return AttributeTier.ESSENTIAL, AttributeCategory.CRITICAL_PERSONAL_FACT, 0.96, "compatibility_spec", "Verified taxonomy compatibility aspect required for fit"
            return AttributeTier.HIGH_VALUE, AttributeCategory.PRODUCT_FACT, 0.78, "compatibility_spec", "Verified taxonomy compatibility aspect"

        if key in {"size", "shoe_width"}:
            if is_wearable or (is_required and is_variation):
                return AttributeTier.ESSENTIAL, AttributeCategory.CRITICAL_PERSONAL_FACT, 0.94, "fit_sizing", "Verified taxonomy sizing/fit requirement"
            if usage == "RECOMMENDED" or is_variation:
                return AttributeTier.HIGH_VALUE, AttributeCategory.PRODUCT_FACT, 0.72, "fit_sizing", "Verified recommended taxonomy dimension aspect"
            return AttributeTier.OPTIONAL, AttributeCategory.PRODUCT_FACT, 0.45, "fit_sizing", "Optional taxonomy sizing aspect"

        if key == "department":
            if is_wearable:
                return AttributeTier.HIGH_VALUE, AttributeCategory.BUYER_PREFERENCE, 0.82, "fit_sizing", "Verified taxonomy target department or gender"
            return AttributeTier.OPTIONAL, AttributeCategory.PRODUCT_FACT, 0.45, "fit_sizing", "Optional taxonomy department aspect"

        if key == "product_subtype":
            if subtype_unresolved:
                return AttributeTier.ESSENTIAL, AttributeCategory.BUYER_PREFERENCE, 0.93, "subtype_definition", "Verified taxonomy Type/Style resolves functional subtype"
            return AttributeTier.HIGH_VALUE, AttributeCategory.PRODUCT_FACT, 0.72, None, "Verified taxonomy Type/Style aspect"

        if key == "use_case":
            return AttributeTier.OPTIONAL, AttributeCategory.BUYER_PREFERENCE, 0.55, None, "Verified taxonomy intended-use aspect"

        if key in {"finish", "condition", "brand"}:
            base = 0.30 if key == "brand" else (0.44 if key == "finish" else 0.40)
            return AttributeTier.OPTIONAL, AttributeCategory.BUYER_PREFERENCE, base, "appearance_condition" if key in {"finish", "condition"} else None, "Optional taxonomy preference (never required before search unless critical)"

        is_dim_key = key in {"dimensions", "item_width", "item_height", "item_length", "item_depth", "item_dimensions", "cutting_width"}
        if is_dim_key or key in {"material", "mounting_type", "power_source", "handedness", "platform"}:
            pg_phys = "physical_fit" if (is_dim_key or key == "material") else None
            if is_required:
                return AttributeTier.ESSENTIAL, AttributeCategory.CRITICAL_PERSONAL_FACT, 0.90, pg_phys, "Required taxonomy structural/physical aspect"
            if is_dim_key:
                # Purely taxonomy-driven classification (zero hardcoded product-name lists)
                if usage == "RECOMMENDED" or is_variation or has_structured_values:
                    return AttributeTier.HIGH_VALUE, AttributeCategory.PRODUCT_FACT, 0.88, pg_phys, "Taxonomy physical dimensions"
                return AttributeTier.OPTIONAL, AttributeCategory.PRODUCT_FACT, 0.35, pg_phys, "Optional taxonomy dimensions"
            return AttributeTier.HIGH_VALUE, AttributeCategory.BUYER_PREFERENCE, 0.78, pg_phys, "Taxonomy physical/structural buyer preference"

        if key == "features":
            if bool(_WORK_POSTURE_CONTEXT_RE.search(intended_use_low)) and usage == "RECOMMENDED":
                return AttributeTier.HIGH_VALUE, AttributeCategory.BUYER_PREFERENCE, 0.74, "ergonomics_comfort", "Verified taxonomy feature aspect relevant to buyer context"
            return AttributeTier.OPTIONAL, AttributeCategory.PRODUCT_FACT, 0.40, None, "Catalog feature specification"

        # Universal taxonomy-driven technical/functional attribute classification (zero hardcoded category or spec lists)
        if usage == "RECOMMENDED" or is_required or is_variation or mode == "SELECTION_ONLY" or has_structured_values:
            score = 0.86 if (usage == "RECOMMENDED" or is_required) else 0.76
            return AttributeTier.HIGH_VALUE, AttributeCategory.PRODUCT_FACT, score, None, f"Verified taxonomy functional specification ({usage.lower()})"

        return AttributeTier.OPTIONAL, AttributeCategory.PRODUCT_FACT, 0.32, None, "Optional eBay taxonomy aspect"

    @classmethod
    def discover(
        cls,
        query: str,
        active_state: Optional[Dict[str, Any]] = None,
        constraints: Optional[Dict[str, Any]] = None,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
        item_evidence: Optional[Dict[str, Any]] = None,
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
    ) -> Tuple[Dict[str, Any], List[DiscoveredAttribute]]:
        """Discover and classify attributes dynamically from all 5 Phase 3 sources."""
        from backend.conversation.task_resolver import TaskResolver

        merged_state = dict(active_state or {})
        if category_id and "category_id" not in merged_state:
            merged_state["category_id"] = category_id
        if category_name and "category_name" not in merged_state:
            merged_state["category_name"] = category_name
        ctx = cls.extract_turn_context(query, merged_state, constraints)
        st = active_state or {}
        known = ctx["known"]
        pref_states = ctx["preference_states"]

        product_text = ctx["product"] or ctx["search_query"] or ctx["spec_text"]
        product_low = str(product_text).lower()
        intended_use = str(ctx.get("intended_use") or "")
        intended_use_low = intended_use.lower()

        # Source 1: Resolve verified numeric eBay category when available (never treat provisional cat:* IDs as official)
        cat_id = category_id or ctx.get("category_id")
        if cat_id and (str(cat_id).startswith("cat:") or not str(cat_id).isdigit()):
            cat_id = None
        cat_name = category_name or ctx.get("category_name")
        prod_words = re.findall(r"[a-z]+", product_low)
        head_word = prod_words[-1] if prod_words else ""
        head_singular = head_word[:-1] if len(head_word) > 3 and head_word.endswith("s") else head_word

        ambiguous_category_reason = False
        if not cat_id and product_text:
            try:
                from backend.ebay.category_resolver import CategoryResolver

                r_id, r_name, r_src = CategoryResolver.resolve_category_sync(
                    product_text,
                    intended_use=intended_use,
                    subtype=str(ctx.get("product_subtype") or ""),
                )
                # Guard against modifier words (e.g. "desktop" in "desktop calculator") hijacking
                # category resolution away from the product's head noun.
                if (
                    r_name
                    and len(prod_words) >= 2
                    and len(head_singular) >= 4
                    and head_singular not in r_name.lower()
                ):
                    h_id, h_name, h_src = CategoryResolver.resolve_category_sync(
                        head_word,
                        intended_use=intended_use,
                        subtype=str(ctx.get("product_subtype") or ""),
                    )
                    if h_id and h_name and head_singular in h_name.lower():
                        r_id, r_name, r_src = h_id, h_name, h_src
                if r_src == "Ambiguous":
                    ambiguous_category_reason = True
                elif r_id and str(r_id).isdigit():
                    cat_id = str(r_id)
                if r_name and not ambiguous_category_reason:
                    cat_name = r_name
            except Exception:
                pass
        ctx["resolved_category_id"] = cat_id
        ctx["resolved_category_name"] = cat_name
        ctx["category_ambiguous"] = ambiguous_category_reason
        cat_low = str(cat_name or "").lower()

        # Source 3: Fetch eBay Taxonomy aspects
        raw_aspects = list(taxonomy_aspects) if taxonomy_aspects is not None else []
        if not raw_aspects:
            cat_tax_map = st.get("category_taxonomy") or (constraints or {}).get("category_taxonomy")
            if isinstance(cat_tax_map, dict) and cat_tax_map:
                raw_aspects = [
                    {
                        "localizedAspectName": str(k),
                        "aspectConstraint": {"aspectUsage": "RECOMMENDED"},
                        "aspectValues": [{"localizedValue": str(v)} for v in (vals or []) if v is not None],
                    }
                    for k, vals in cat_tax_map.items()
                    if k
                ]
        if not raw_aspects and cat_id and not str(cat_id).startswith("cat:"):
            try:
                from backend.ebay.aspect_discovery import AspectDiscovery

                raw_aspects = AspectDiscovery.get_aspects_for_category_sync(str(cat_id)) or []
            except Exception:
                raw_aspects = []

        # Synchronize query / product tokens against loaded category taxonomy aspectValues
        q_scan_low = f"{ctx.get('spec_text') or ''} {product_low}".lower().strip()
        if raw_aspects and q_scan_low:
            for asp in raw_aspects:
                if not isinstance(asp, dict):
                    continue
                a_name = str(asp.get("localizedAspectName") or "").strip()
                a_key = _normalize_key(a_name)
                for v_obj in asp.get("aspectValues") or []:
                    v_str = str(v_obj.get("localizedValue") if isinstance(v_obj, dict) else v_obj or "").strip()
                    if not v_str or len(v_str) < 2:
                        continue
                    v_low = v_str.lower()
                    if re.search(r"\b" + re.escape(v_low) + r"\b", q_scan_low):
                        if a_key == "brand" and (
                            v_low in TaskResolver.COLOR_KEYWORDS
                            or v_low in TaskResolver.MATERIAL_KEYWORDS
                            or v_low in TaskResolver.FEATURE_KEYWORDS
                            or bool(re.search(rf"\b{re.escape(v_low)}\s+(?:office|software|suite|app|tools|application|service)\b", q_scan_low))
                            or bool(re.search(rf"\b(?:using|with)\s+{re.escape(v_low)}\b", q_scan_low))
                        ):
                            continue
                        if a_key == "product_subtype":
                            p_clean = product_low.strip()
                            if v_low != p_clean and v_low != cat_low.strip():
                                ctx["product_subtype"] = v_low
                                ctx["subtype_resolved"] = True
                                known["product_subtype"] = v_low
                                known["subtype_resolved"] = True
                                ctx["aspects"].setdefault(a_name, [v_str])
                                break
                        else:
                            if a_key not in known:
                                known[a_key] = v_str
                            ctx["aspects"].setdefault(a_name, [v_str])
                            break

        # Source 4: Extract item-specific evidence (only when aligned with active product head noun)
        raw_ev_obj = (item_evidence or {}).get("search_evidence") or st.get("search_evidence") or {}
        ev_query_low = str(raw_ev_obj.get("query") or "").lower().strip()
        ev_matches_product = True
        if ev_query_low and head_singular and len(head_singular) >= 3:
            if head_singular not in ev_query_low and ev_query_low not in product_low:
                ev_matches_product = False
        items = list(((item_evidence or {}).get("items") or st.get("items") or []) if ev_matches_product else [])
        unexplored = list(((item_evidence or {}).get("unexplored_aspects") or st.get("unexplored_aspects") or []) if ev_matches_product else [])
        search_ev = raw_ev_obj if ev_matches_product else {}
        observed_item_aspects, has_cluster_ambiguity = _extract_item_evidence_aspects(
            items, unexplored_aspects=unexplored, search_evidence=search_ev
        )

        # Detect umbrella/subtype ambiguity and prerequisite guidance (Source 1 + Source 4 + UniversalCategoryInspector)
        umbrella_info = None
        prereq_info = None
        try:
            from backend.conversation.category_inspector import UniversalCategoryInspector

            umbrella_info = UniversalCategoryInspector.inspect_umbrella_activity(ctx["spec_text"] or product_text)
            prereq_info = UniversalCategoryInspector.requires_prerequisite_guidance(
                product_text,
                ctx["spec_text"] or query,
                current_aspects=ctx["aspects"],
                category_id=cat_id,
            )
        except Exception:
            pass

        # Structural domain cues derived from taxonomy metadata, prerequisite inspector, and relational syntax
        def _asp_str(a) -> str:
            return str(a.get("localizedAspectName") or "") if isinstance(a, dict) else str(a or "")

        def _asp_req(a) -> bool:
            return bool((a.get("aspectConstraint") or {}).get("aspectRequired")) if isinstance(a, dict) else False

        def _asp_var(a) -> bool:
            return bool((a.get("aspectConstraint") or {}).get("aspectEnabledForVariations")) if isinstance(a, dict) else False

        has_taxonomy_compat = any(
            _normalize_key(_asp_str(a)) == "compatibility"
            or _asp_str(a).lower() in {"compatible make", "compatible model", "vehicle compatibility", "make", "socket", "lens mount"}
            for a in raw_aspects
        )
        has_prereq_compat = bool(
            prereq_info
            and any(_normalize_key(str(pa.get("name") or "")) == "compatibility" for pa in (prereq_info.get("aspects") or []) if isinstance(pa, dict))
        )
        has_host_compat_need = bool(
            has_taxonomy_compat
            or has_prereq_compat
            or _COMPATIBILITY_RELATIONAL_RE.search(product_low)
        )
        is_exact_vehicle_or_part = bool(
            any(_asp_str(a).lower() in {"compatible make", "compatible model", "vehicle compatibility", "make"} or (_normalize_key(_asp_str(a)) == "compatibility" and _asp_req(a)) for a in raw_aspects)
            or has_prereq_compat
            or _COMPATIBILITY_RELATIONAL_RE.search(product_low)
        )
        is_wearable = bool(
            any(
                _normalize_key(_asp_str(a)) in {"size", "shoe_size", "clothing_size", "apparel_size", "ring_size", "waist_size", "chest_size", "shoe_width", "glove_size", "hat_size"}
                or (_normalize_key(_asp_str(a)) == "size" and (_asp_req(a) or _asp_var(a) or any(_normalize_key(_asp_str(b)) == "department" for b in raw_aspects)))
                for a in raw_aspects
            )
            or bool(
                prereq_info
                and any(_normalize_key(str(pa.get("name") or "")) == "size" and pa.get("required") for pa in (prereq_info.get("aspects") or []) if isinstance(pa, dict))
            )
        )

        has_taxonomy_subtype = any(_normalize_key(_asp_str(a)) == "product_subtype" and len(a.get("aspectValues") or []) >= 2 for a in raw_aspects if isinstance(a, dict))
        has_other_recommended_buyer_pref = any(
            _normalize_key(_asp_str(a)) in {"power_source", "mounting_type", "dimensions"}
            for a in raw_aspects
            if isinstance(a, dict)
        )
        enough_tech_spec = bool(known.get("model") or len(ctx["aspects"]) >= 2 or (known.get("brand") and len(known) >= 4))
        subtype_unresolved = bool(
            (ctx.get("product_subtype") == "unresolved" and not ctx.get("subtype_resolved"))
            or (umbrella_info is not None and not ctx.get("subtype_resolved"))
            or (has_cluster_ambiguity and not ctx.get("subtype_resolved"))
            or (ambiguous_category_reason and not ctx.get("subtype_resolved"))
            or (
                not ctx.get("subtype_resolved")
                and not st.get("product_type_clarified")
                and has_taxonomy_subtype
                and not enough_tech_spec
                and not is_exact_vehicle_or_part
                and not is_wearable
                and not has_other_recommended_buyer_pref
                and len(prod_words) <= 2
            )
        )

        discovered: Dict[str, DiscoveredAttribute] = {}

        _KEY_ALIASES = {
            "use_case": ("use_case", "usage_context", "intended_use"),
            "usage_context": ("use_case", "usage_context", "intended_use"),
            "intended_use": ("use_case", "usage_context", "intended_use"),
            "finish": ("finish", "color"),
            "color": ("finish", "color"),
            "material": ("material", "material_detail"),
            "material_detail": ("material", "material_detail"),
            "model": ("model", "product_family"),
            "product_family": ("model", "product_family"),
        }

        def _resolve_status(slot_key: str) -> Tuple[str, Any]:
            alias_family = _KEY_ALIASES.get(slot_key, (slot_key,))
            if slot_key == "product_subtype":
                if ctx.get("subtype_resolved") and ctx.get("product_subtype") not in {None, "", "unresolved"}:
                    return "answered", ctx.get("product_subtype")
                for ak in alias_family:
                    if ak in pref_states:
                        return pref_states[ak], None
                return "missing", None
            for ak in alias_family:
                if ak in known and known[ak] not in (None, "", [], {}):
                    return "answered", known[ak]
            for ak in alias_family:
                if ak in pref_states:
                    return pref_states[ak], None
            return "missing", None

        def _register(attr: DiscoveredAttribute) -> None:
            existing = discovered.get(attr.key)
            if existing is None:
                discovered[attr.key] = attr
                return
            # Upgrade options / taxonomy verification while keeping highest meaningful tier
            tier_rank = {
                AttributeTier.ESSENTIAL: 4,
                AttributeTier.HIGH_VALUE: 3,
                AttributeTier.OPTIONAL: 2,
                AttributeTier.IRRELEVANT: 1,
            }
            if attr.provenance == AttributeProvenance.ITEM_EVIDENCE and attr.options:
                existing.options = list(dict.fromkeys(attr.options))[:8]
            elif not existing.options and attr.options:
                existing.options = list(dict.fromkeys(attr.options))[:8]
            else:
                existing.options = list(dict.fromkeys((existing.options or []) + (attr.options or [])))[:8]
            if attr.verified_by_taxonomy and not existing.verified_by_taxonomy:
                existing.verified_by_taxonomy = True
                existing.taxonomy_aspect_name = attr.taxonomy_aspect_name or existing.taxonomy_aspect_name
                if existing.provenance == AttributeProvenance.CONTEXTUAL_KNOWLEDGE:
                    existing.provenance = AttributeProvenance.VERIFIED_TAXONOMY
            if attr.verified_by_taxonomy:
                existing.aspect_required = existing.aspect_required or attr.aspect_required
                existing.cardinality = attr.cardinality or existing.cardinality
                existing.data_type = attr.data_type or existing.data_type
                existing.advanced_data_type = attr.advanced_data_type or existing.advanced_data_type
                existing.aspect_mode = attr.aspect_mode or existing.aspect_mode
                existing.aspect_usage = attr.aspect_usage or existing.aspect_usage
                existing.variation_enabled = existing.variation_enabled or attr.variation_enabled
                if attr.value_constraints:
                    existing.value_constraints = list(attr.value_constraints)
            if tier_rank[attr.tier] > tier_rank[existing.tier]:
                existing.tier = attr.tier
                existing.impact_score = max(existing.impact_score, attr.impact_score)
            if attr.pair_group and not existing.pair_group:
                existing.pair_group = attr.pair_group
            if attr.category and existing.category == AttributeCategory.PRODUCT_FACT:
                existing.category = attr.category

        # --- Populate Source 3: Verified eBay Taxonomy Aspects ---
        for asp in raw_aspects:
            if not isinstance(asp, dict):
                continue
            loc_name = str(asp.get("localizedAspectName") or "").strip()
            if not loc_name:
                continue
            key = _normalize_key(loc_name)
            constraint = asp.get("aspectConstraint") or {}
            if not isinstance(constraint, dict):
                constraint = {}
            user_explicit_identifier = bool(
                key in known
                or any(key in str(r.get("field", "")).lower() for r in ((constraints or {}).get("requirements") or []) if isinstance(r, dict))
                or (key in {"mpn", "gtin", "upc", "ean", "isbn"} and any(k in product_low for k in (key, f"{key}:", f"{key}=")))
            )
            tier, attr_cat, score, pg, why = cls._classify_taxonomy_aspect(
                asp,
                product_low=product_low,
                category_low=cat_low,
                intended_use_low=intended_use_low,
                has_host_compat_need=is_exact_vehicle_or_part,
                is_wearable=is_wearable,
                subtype_unresolved=subtype_unresolved,
                user_explicit_asked=user_explicit_identifier,
            )
            vals = [
                str(v.get("localizedValue")).strip()
                for v in (asp.get("aspectValues") or [])
                if isinstance(v, dict) and v.get("localizedValue")
                and not is_taxonomy_noise_value(v.get("localizedValue"))
            ]
            # Ground options strictly in observed candidate evidence; never expose raw alphabetical taxonomy dumps
            observed_vals = observed_item_aspects.get(loc_name) or observed_item_aspects.get(key)
            if not observed_vals:
                for obs_k, obs_v in observed_item_aspects.items():
                    if _normalize_key(obs_k) == key:
                        observed_vals = obs_v
                        break
            if observed_vals:
                grounded_vals = [
                    str(ov).strip()
                    for ov in observed_vals
                    if ov and not is_taxonomy_noise_value(ov)
                ]
                opts_to_register = list(dict.fromkeys(grounded_vals))[:6]
            else:
                opts_to_register = []
            val_constraints = [
                {"value": v.get("localizedValue"), "valueConstraints": v.get("valueConstraints")}
                for v in (asp.get("aspectValues") or [])
                if isinstance(v, dict) and v.get("valueConstraints")
            ]
            status, val = _resolve_status(key)
            # Generic apparel sizes must not satisfy a numerical shoe-size aspect.
            # Preserve the answer as unresolved instead of fabricating a conversion.
            if key == "size" and "shoe" in loc_name.lower() and val is not None:
                values = val if isinstance(val, list) else [val]
                if any(re.fullmatch(r"(?:[2-9]?x{0,3}[sml]|small|medium|large)",
                                    str(v).strip(), re.I) for v in values):
                    status, val = "missing", None
            _register(
                DiscoveredAttribute(
                    key=key,
                    label=loc_name,
                    tier=tier,
                    provenance=AttributeProvenance.VERIFIED_TAXONOMY,
                    verified_by_taxonomy=True,
                    reason=why,
                    impact_score=score,
                    known_value=val,
                    state=status,
                    options=opts_to_register,
                    taxonomy_aspect_name=loc_name,
                    pair_group=pg,
                    aspect_required=bool(constraint.get("aspectRequired", False)),
                    cardinality=constraint.get("itemToAspectCardinality") or constraint.get("aspectCardinality"),
                    data_type=constraint.get("aspectDataType"),
                    advanced_data_type=constraint.get("aspectAdvancedDataType"),
                    aspect_mode=constraint.get("aspectMode"),
                    aspect_usage=constraint.get("aspectUsage"),
                    variation_enabled=bool(constraint.get("aspectEnabledForVariations", False)),
                    value_constraints=val_constraints,
                    category=attr_cat,
                    evidence_source=EvidenceSource.USER_EXPLICIT if user_explicit_identifier else EvidenceSource.TAXONOMY_DEFAULT,
                )
            )

        # --- Populate Source 4: Item-Specific Evidence ---
        for obs_name, obs_vals in observed_item_aspects.items():
            key = _normalize_key(obs_name)
            status, val = _resolve_status(key)
            low = obs_name.lower()
            is_noise = is_taxonomy_noise_aspect(obs_name, category_or_product=product_text or cat_name)
            in_taxonomy = key in discovered and discovered[key].verified_by_taxonomy
            if is_noise:
                obs_tier = AttributeTier.IRRELEVANT
            elif in_taxonomy:
                obs_tier = discovered[key].tier
            elif key in {"color", "finish", "condition", "brand"} or (raw_aspects and key not in known):
                obs_tier = AttributeTier.OPTIONAL
            else:
                obs_tier = AttributeTier.HIGH_VALUE
            _register(
                DiscoveredAttribute(
                    key=key,
                    label=obs_name,
                    tier=obs_tier,
                    provenance=AttributeProvenance.ITEM_EVIDENCE,
                    verified_by_taxonomy=in_taxonomy,
                    reason="Observed across matching eBay listing item specifics",
                    impact_score=0.0 if is_noise else (0.70 if obs_tier == AttributeTier.HIGH_VALUE else 0.45),
                    known_value=val,
                    state=status,
                    options=obs_vals[:6],
                    category=AttributeCategory.UNVERIFIABLE if is_noise else (AttributeCategory.BUYER_PREFERENCE if key in {"color", "finish", "condition", "brand"} else AttributeCategory.PRODUCT_FACT),
                )
            )

        # --- Populate Source 1 & 2: Product Subtype + Intended Use ---
        if subtype_unresolved or umbrella_info or has_cluster_ambiguity:
            st_status, st_val = _resolve_status("product_subtype")
            opts: List[str] = []
            if umbrella_info and umbrella_info.get("subtypes"):
                opts = list(umbrella_info["subtypes"])[:5]
            elif "product_subtype" in discovered and discovered["product_subtype"].options:
                opts = list(discovered["product_subtype"].options)[:5]
            elif search_ev.get("category_clusters"):
                opts = [
                    str(c.get("category_name")).strip()
                    for c in (search_ev.get("category_clusters") or [])
                    if isinstance(c, dict) and c.get("category_name")
                ][:5]
            is_work_posture = bool(_WORK_POSTURE_CONTEXT_RE.search(intended_use_low))
            _register(
                DiscoveredAttribute(
                    key="product_subtype",
                    label=f"{product_text.title() if product_text else 'Product'} Subtype".strip(),
                    tier=AttributeTier.ESSENTIAL,
                    provenance=AttributeProvenance.USER_INTENT if intended_use else AttributeProvenance.CONTEXTUAL_KNOWLEDGE,
                    verified_by_taxonomy=bool("product_subtype" in discovered and discovered["product_subtype"].verified_by_taxonomy),
                    reason=(
                        f"Intended use ('{intended_use}') spans multiple functional subtypes; clarifying prevents irrelevant results."
                        if intended_use
                        else "Product term spans multiple distinct functional types."
                    ),
                    impact_score=0.98,
                    known_value=st_val,
                    state=st_status,
                    options=opts,
                    pair_group="ergonomics_comfort" if is_work_posture else "subtype_definition",
                    category=AttributeCategory.BUYER_PREFERENCE,
                )
            )

        # Universal specification coverage count (zero fixed key lists, deduplicating alias keys)
        product_norm = _alnum_key(product_low)
        _meta_ignore_keys = {
            "product", "search_query", "subtype_resolved", "budget",
            "budget_min", "budget_max", "price_min", "price_max", "currency", "exclusions",
            "intended_use", "usage_context", "product_family",
            "brand", "model",
        }
        spec_count = sum(
            1
            for k, v in known.items()
            if k not in _meta_ignore_keys
            and v not in (None, "", [], {}, "unresolved")
            and not _value_implied_by_product(v, product_norm)
        )
        has_detailed_spec = bool(
            (spec_count >= 2 and (known.get("model") or known.get("brand")))
            or spec_count >= 3
        )

        # --- Populate Source 5: Contextual Product Knowledge (never marked taxonomy-verified!) ---
        cls._discover_contextual_knowledge(
            product_low=product_low,
            cat_low=cat_low,
            intended_use_low=intended_use_low,
            prereq_info=prereq_info,
            is_exact_vehicle_or_part=is_exact_vehicle_or_part,
            is_wearable=is_wearable,
            subtype_unresolved=subtype_unresolved,
            has_detailed_spec=has_detailed_spec,
            discovered=discovered,
            resolve_status=_resolve_status,
            register=_register,
            known=known,
        )

        # Register Intended Use when answered or when all discovered category attributes are catalog PRODUCT_FACTs
        uc_status, uc_val = _resolve_status("use_case")
        has_askable_domain_attr = any(
            a.key not in {"budget", "condition", "brand", "model", "finish", "color", "use_case", "usage_context"}
            and a.tier in {AttributeTier.ESSENTIAL, AttributeTier.HIGH_VALUE}
            and a.category in {AttributeCategory.BUYER_PREFERENCE, AttributeCategory.CRITICAL_PERSONAL_FACT}
            for a in discovered.values()
        )
        if uc_status == "answered" or (not has_detailed_spec and product_low and not is_exact_vehicle_or_part and not has_askable_domain_attr):
            _register(
                DiscoveredAttribute(
                    key="use_case",
                    label="Intended Use",
                    tier=AttributeTier.HIGH_VALUE if not has_detailed_spec else AttributeTier.OPTIONAL,
                    provenance=AttributeProvenance.USER_INTENT,
                    verified_by_taxonomy=False,
                    reason="Clarifies functional priorities based on how the product will be used",
                    impact_score=0.89,
                    known_value=uc_val,
                    state=uc_status,
                    options=[],
                    category=AttributeCategory.BUYER_PREFERENCE,
                )
            )

        # Budget: HIGH_VALUE when specs are sparse / variance is high; OPTIONAL once technical/functional clarity exists.
        # NEVER promoted to sole universal readiness gate.
        budget_options = _derive_evidence_budget_options(items)
        b_status, b_val = _resolve_status("budget")
        _register(
            DiscoveredAttribute(
                key="budget",
                label="Budget",
                tier=AttributeTier.OPTIONAL if has_detailed_spec else AttributeTier.HIGH_VALUE,
                provenance=AttributeProvenance.CONTEXTUAL_KNOWLEDGE,
                verified_by_taxonomy=False,
                reason="Contextual price range helps rank listings cleanly without acting as sole search gate",
                impact_score=0.42 if has_detailed_spec else 0.92,
                known_value=b_val,
                state=b_status,
                options=budget_options,
                category=AttributeCategory.BUYER_PREFERENCE,
            )
        )

        # Universal context / use-case gate: budget alone must never unlock recommendations
        # when no functional requirement is known yet. This is category-independent and asks
        # one high-value question; the LLM refines its wording in the user-facing path.
        def _known_adds_signal(slot_key: str) -> bool:
            if slot_key in _meta_ignore_keys or slot_key in {"brand", "condition", "finish", "color"}:
                return False
            v = known.get(slot_key)
            if v in (None, "", [], {}, "unresolved"):
                return False
            return not _value_implied_by_product(v, product_norm)

        extra_user_aspects = {
            ak: av
            for ak, av in (ctx.get("aspects") or {}).items()
            if not _value_implied_by_product(av, product_norm)
        }
        has_meaningful_user_signal = any(
            _known_adds_signal(k) for k in known
        ) or bool(extra_user_aspects)
        has_material_discovered = any(
            a.key not in {"budget", "condition", "brand", "model", "connectivity", "finish", "color", "use_case", "usage_context"}
            and a.tier in {AttributeTier.ESSENTIAL, AttributeTier.HIGH_VALUE}
            and a.category in {AttributeCategory.BUYER_PREFERENCE, AttributeCategory.CRITICAL_PERSONAL_FACT}
            and a.state != "delegated"
            for a in discovered.values()
        )
        if (
            product_low
            and not has_meaningful_user_signal
            and not has_material_discovered
            and not (ctx.get("subtype_resolved") and ctx.get("product_subtype"))
        ):
            u_status, u_val = _resolve_status("usage_context")
            _register(
                DiscoveredAttribute(
                    key="usage_context",
                    label="Main Use and Environment",
                    tier=AttributeTier.HIGH_VALUE,
                    provenance=AttributeProvenance.CONTEXTUAL_KNOWLEDGE,
                    verified_by_taxonomy=False,
                    reason=(
                        "Budget alone does not identify the user's intended use, environment, "
                        "or must-have capability; one contextual question prevents irrelevant matches."
                    ),
                    impact_score=0.90,
                    known_value=u_val,
                    state=u_status,
                    category=AttributeCategory.BUYER_PREFERENCE,
                )
            )

        cond_status, cond_val = _resolve_status("condition")
        _register(
            DiscoveredAttribute(
                key="condition",
                label="Item Condition",
                tier=AttributeTier.OPTIONAL,
                provenance=AttributeProvenance.VERIFIED_TAXONOMY if ("condition" in discovered and discovered["condition"].verified_by_taxonomy) else AttributeProvenance.CONTEXTUAL_KNOWLEDGE,
                verified_by_taxonomy=bool("condition" in discovered and discovered["condition"].verified_by_taxonomy),
                reason="Optional condition preference (New, Open box, Used, Refurbished)",
                impact_score=0.40,
                known_value=cond_val,
                state=cond_status,
                options=["New", "Open box", "Used"],
                pair_group="appearance_condition",
                category=AttributeCategory.BUYER_PREFERENCE,
            )
        )

        ordered = sorted(
            discovered.values(),
            key=lambda a: (
                {
                    AttributeTier.ESSENTIAL: 0,
                    AttributeTier.HIGH_VALUE: 1,
                    AttributeTier.OPTIONAL: 2,
                    AttributeTier.IRRELEVANT: 3,
                }[a.tier],
                -a.impact_score,
                0 if a.verified_by_taxonomy else 1,
                a.key,
            ),
        )
        return ctx, ordered

    @classmethod
    def _discover_contextual_knowledge(
        cls,
        *,
        product_low: str,
        cat_low: str,
        intended_use_low: str,
        prereq_info: Optional[Dict[str, Any]],
        is_exact_vehicle_or_part: bool,
        is_wearable: bool,
        subtype_unresolved: bool,
        has_detailed_spec: bool,
        discovered: Dict[str, DiscoveredAttribute],
        resolve_status,
        register,
        known: Dict[str, Any],
    ) -> None:
        """Add category-independent contextual attributes distinctly labeled CONTEXTUAL_KNOWLEDGE (zero static option arrays)."""
        if prereq_info and isinstance(prereq_info.get("aspects"), list):
            for pa in prereq_info["aspects"][:3]:
                if not isinstance(pa, dict) or not pa.get("name"):
                    continue
                k = _normalize_key(str(pa["name"]))
                st_s, st_v = resolve_status(k)
                register(
                    DiscoveredAttribute(
                        key=k,
                        label=str(pa["name"]),
                        tier=AttributeTier.ESSENTIAL if pa.get("required") else AttributeTier.HIGH_VALUE,
                        provenance=AttributeProvenance.CONTEXTUAL_KNOWLEDGE,
                        verified_by_taxonomy=False,
                        reason=str(pa.get("reason") or "Contextual prerequisite dimension"),
                        impact_score=0.90 if pa.get("required") else 0.78,
                        known_value=st_v,
                        state=st_s,
                        options=list(pa.get("options") or [])[:5],
                        category=AttributeCategory.CRITICAL_PERSONAL_FACT if pa.get("required") else AttributeCategory.BUYER_PREFERENCE,
                    )
                )

        # 1. Buyer-context posture & comfort relevance when intended use is prolonged work/study and subtype or material context is active
        is_work_posture = bool(_WORK_POSTURE_CONTEXT_RE.search(intended_use_low))
        if (is_work_posture and (subtype_unresolved or bool(known.get("material")))) or bool(known.get("ergonomics")):
            erg_status, erg_val = resolve_status("ergonomics")
            if erg_status == "missing" and known.get("features"):
                f_str = " ".join(str(x).lower() for x in (known["features"] if isinstance(known["features"], list) else [known["features"]]))
                if _ERGONOMIC_SIGNAL_RE.search(f_str):
                    erg_status, erg_val = "answered", known["features"]
            verified_feat_opts = list(discovered["features"].options)[:4] if ("features" in discovered and discovered["features"].options) else []
            register(
                DiscoveredAttribute(
                    key="ergonomics",
                    label="Ergonomics & Comfort Features",
                    tier=AttributeTier.HIGH_VALUE if is_work_posture else AttributeTier.OPTIONAL,
                    provenance=AttributeProvenance.CONTEXTUAL_KNOWLEDGE,
                    verified_by_taxonomy=False,
                    reason="Buyer intended use involves prolonged workspace/posture comfort",
                    impact_score=0.91 if is_work_posture else 0.45,
                    known_value=erg_val,
                    state=erg_status,
                    options=verified_feat_opts,
                    pair_group="ergonomics_comfort",
                    category=AttributeCategory.BUYER_PREFERENCE,
                )
            )

        # 2. Universal host/vehicle compatibility when required by taxonomy or relational syntax
        if is_exact_vehicle_or_part and "compatibility" not in discovered:
            c_status, c_val = resolve_status("compatibility")
            register(
                DiscoveredAttribute(
                    key="compatibility",
                    label="Compatible Model or Vehicle",
                    tier=AttributeTier.ESSENTIAL,
                    provenance=AttributeProvenance.CONTEXTUAL_KNOWLEDGE,
                    verified_by_taxonomy=False,
                    reason="Exact fit depends on compatible host device or vehicle model",
                    impact_score=0.97,
                    known_value=c_val,
                    state=c_status,
                    options=[],
                    pair_group="compatibility_spec",
                    category=AttributeCategory.CRITICAL_PERSONAL_FACT,
                )
            )

        # 3. Universal personal sizing when required by taxonomy variation/sizing metadata
        if is_wearable and "size" not in discovered:
            s_status, s_val = resolve_status("size")
            register(
                DiscoveredAttribute(
                    key="size",
                    label="Size",
                    tier=AttributeTier.ESSENTIAL,
                    provenance=AttributeProvenance.CONTEXTUAL_KNOWLEDGE,
                    verified_by_taxonomy=False,
                    reason="Personal sizing requirement for fitted item",
                    impact_score=0.95,
                    known_value=s_val,
                    state=s_status,
                    options=[],
                    pair_group="fit_sizing",
                    category=AttributeCategory.CRITICAL_PERSONAL_FACT,
                )
            )

        # 4. Optional finish/color tracking when material or finish is in buyer context and not yet in taxonomy
        if (known.get("material") or known.get("finish") or known.get("color")) and "finish" not in discovered:
            f_status, f_val = _resolve_status("finish") if hasattr(cls, "_resolve_status") else resolve_status("finish")
            if f_status == "missing" and known.get("color"):
                f_status, f_val = "answered", known["color"]
            register(
                DiscoveredAttribute(
                    key="finish",
                    label="Finish or Color",
                    tier=AttributeTier.OPTIONAL,
                    provenance=AttributeProvenance.CONTEXTUAL_KNOWLEDGE,
                    verified_by_taxonomy=False,
                    reason="Optional aesthetic finish or color preference",
                    impact_score=0.46,
                    known_value=f_val,
                    state=f_status,
                    options=[],
                    taxonomy_aspect_name="Color",
                    pair_group="appearance_condition",
                    category=AttributeCategory.BUYER_PREFERENCE,
                )
            )


class AdaptiveQuestionSelector:
    """Selects at most one focused question (optionally grouping 2 related preferences)."""

    @classmethod
    def select_next_question(
        cls,
        ctx: Dict[str, Any],
        attributes: List[DiscoveredAttribute],
        include_optional: bool = True,
    ) -> Optional[InterviewQuestion]:
        asked_keys = set(ctx.get("asked_keys") or [])
        directives = ctx.get("directives") or {}
        known = ctx.get("known") or {}
        user_wants_skip = bool(directives.get("skip_optional") or directives.get("delegated") or directives.get("flexible"))

        # Value of Information (VoI) Gate:
        # Never interrogate the buyer about discoverable PRODUCT_FACT specs (RAM, CPU, flight time, control range, megapixels).
        # Only solicit CRITICAL_PERSONAL_FACT (fitment/sizing) or BUYER_PREFERENCE (use case/style/budget).
        candidates = [
            a
            for a in attributes
            if a.state == "missing"
            and a.tier != AttributeTier.IRRELEVANT
            and a.category not in {AttributeCategory.PRODUCT_FACT, AttributeCategory.UNVERIFIABLE}
            and (include_optional or a.tier in {AttributeTier.ESSENTIAL, AttributeTier.HIGH_VALUE})
            and (not user_wants_skip or a.category == AttributeCategory.CRITICAL_PERSONAL_FACT)
            and a.key not in asked_keys
        ]
        if not candidates:
            # Allow one gentle re-check on ESSENTIAL gaps if not yet resolved and still needed,
            # or unfulfilled functional HIGH_VALUE gaps if only budget was answered without functional context.
            recheck_candidates = [
                a for a in attributes
                if (a.state == "missing" or a.state in {"declined", "flexible"})
                and (
                    a.tier == AttributeTier.ESSENTIAL
                    or (a.tier == AttributeTier.HIGH_VALUE and not (known.get("use_case") or known.get("intended_use") or ctx.get("subtype_resolved")) and a.key != "budget")
                )
                and a.category not in {AttributeCategory.PRODUCT_FACT, AttributeCategory.UNVERIFIABLE}
            ]
            if not recheck_candidates:
                return None
            candidates = recheck_candidates

        _tier_order = {
            AttributeTier.ESSENTIAL: 0,
            AttributeTier.HIGH_VALUE: 1,
            AttributeTier.OPTIONAL: 2,
            AttributeTier.IRRELEVANT: 3,
        }
        known = ctx.get("known") or {}

        # Apply Category-Aware Attribute Relevance Engine R(a) = f(C, U, Q, E, P)
        try:
            from artemis.ai.attribute_relevance import AttributeRelevanceEngine
            prod_name = str(ctx.get("product") or ctx.get("search_query") or "")
            cat_name = str(ctx.get("category_name") or ctx.get("category") or "")
            use_c = str(ctx.get("intended_use") or known.get("use_case") or "")
            filtered_candidates = []
            for a in candidates:
                rel = AttributeRelevanceEngine.calculate_relevance(
                    attribute_key=a.key,
                    product=prod_name,
                    category_name=cat_name,
                    use_case=use_c,
                    known_specs=known,
                    catalog_evidence=getattr(a, "options", None) or [],
                )
                if rel >= 0.20:
                    a.impact_score = max(a.impact_score, rel)
                    filtered_candidates.append(a)
            if filtered_candidates:
                candidates = filtered_candidates
        except Exception:
            pass
        has_specific_model = bool(known.get("model") or known.get("product_family"))
        candidates.sort(
            key=lambda a: (
                _tier_order.get(a.tier, 3),
                1 if (a.key == "budget" and not has_specific_model) else 0,
                0 if (
                    a.tier == AttributeTier.ESSENTIAL
                    or a.category == AttributeCategory.CRITICAL_PERSONAL_FACT
                    or a.aspect_required
                    or a.impact_score >= 0.82
                ) else 1,
                -a.impact_score,
                0 if a.verified_by_taxonomy else 1,
                a.key,
            )
        )

        primary = candidates[0]
        grouped: List[DiscoveredAttribute] = [primary]

        # Group at most 1 closely related second attribute sharing pair_group and compatible tier
        if primary.pair_group:
            for other in candidates[1:]:
                if other.pair_group == primary.pair_group and other.key != primary.key:
                    if primary.tier in {AttributeTier.ESSENTIAL, AttributeTier.HIGH_VALUE} and other.tier in {
                        AttributeTier.ESSENTIAL,
                        AttributeTier.HIGH_VALUE,
                    }:
                        grouped.append(other)
                        break
                    if primary.tier == AttributeTier.OPTIONAL and other.tier == AttributeTier.OPTIONAL:
                        grouped.append(other)
                        break

        question_text = cls._compose_question(ctx, grouped)
        option_values: List[str] = []
        _SUPPLY_CHAIN_JARGON_RE = re.compile(
            r"\b(?:ready[- ]to[- ]fly|rtf|bind[- ]and[- ]fly|bnf|bare[- ]tool|diy\s+kit|quadcopter|oem\b|bulk\s+pack|wholesale)\b",
            re.I,
        )
        for g in grouped:
            for opt in g.options[:4]:
                if _SUPPLY_CHAIN_JARGON_RE.search(opt):
                    continue
                if opt not in option_values and not is_delegation_value(opt):
                    option_values.append(opt)
        chips: List[str] = list(option_values)
        if primary.tier == AttributeTier.OPTIONAL and "You can decide the rest" not in chips:
            chips.append("You decide")
            chips.append("Search now")
        elif len(chips) < 4:
            chips.append("Show options now")

        grouped_keys = [g.key for g in grouped]
        budget = ctx.get("budget") or (ctx.get("known") or {}).get("budget")
        if primary.key in {"usage_context", "use_case"}:
            for alias_key in ("usage_context", "use_case"):
                if alias_key not in grouped_keys:
                    grouped_keys.append(alias_key)
            if not budget and "budget" not in grouped_keys:
                grouped_keys.append("budget")
        return InterviewQuestion(
            primary_key=primary.key,
            grouped_keys=grouped_keys,
            question_text=question_text,
            tier=primary.tier,
            provenance=primary.provenance,
            verified_by_taxonomy=any(g.verified_by_taxonomy for g in grouped),
            suggested_chips=chips[:6],
            pending_slot={
                "slot_type": "adaptive_clarification" if primary.tier in {AttributeTier.ESSENTIAL, AttributeTier.HIGH_VALUE} else "adaptive_preference",
                "field": primary.key,
                "aspect_name": primary.taxonomy_aspect_name or primary.label,
                "grouped_fields": grouped_keys,
                "provenance": primary.provenance.value,
                "verified_by_taxonomy": any(g.verified_by_taxonomy for g in grouped),
                "question": question_text,
                "offered_options": option_values[:5],
            },
            reason=primary.reason,
        )

    @staticmethod
    def _clean_use_clause(item_phrase: str, intended_use: str) -> str:
        """Safely append intended use without duplicating semantically overlapping tokens."""
        if not intended_use:
            return ""
        use_clean = intended_use.strip().lower()
        item_clean = item_phrase.strip().lower()

        stopwords = {"for", "in", "to", "and", "a", "an", "the", "with", "this", "that", "these", "item", "product"}
        use_tokens = set(re.findall(r"\w+", use_clean)) - stopwords
        item_tokens = set(re.findall(r"\w+", item_clean)) - stopwords

        if use_tokens & item_tokens:
            return ""
        if re.search(r"\bfor\s+[\w\s]+$", item_clean):
            return ""

        return f" for {intended_use}"

    @staticmethod
    def _format_constraint_value(value: Any) -> str:
        """Normalize scalar or collection constraint values into natural text (never Python list repr)."""
        if value is None:
            return ""
        if isinstance(value, (list, tuple, set)):
            items = [str(v).strip() for v in value if str(v).strip()]
            if not items:
                return ""
            if len(items) == 1:
                return items[0]
            if len(items) == 2:
                return f"{items[0]} or {items[1]}"
            return ", ".join(items[:-1]) + f", or {items[-1]}"
        return str(value).strip()

    @classmethod
    def _compose_question(cls, ctx: Dict[str, Any], grouped: List[DiscoveredAttribute]) -> str:
        """Compose a product-independent, natural buyer question from the active objective and discovered attribute metadata."""
        product = (ctx.get("product") or ctx.get("search_query") or "this item").strip()
        intended_use = str(ctx.get("intended_use") or "").strip()
        budget = ctx.get("budget")
        primary = grouped[0]
        second = grouped[1] if len(grouped) > 1 else None

        ack_parts: List[str] = []
        known = ctx.get("known") or {}
        mat_text = cls._format_constraint_value(known.get("material")).lower()
        if mat_text:
            ack_parts.append(mat_text)
        if product and (not mat_text or mat_text not in product.lower()):
            ack_parts.append(product.lower())
        elif product:
            ack_parts = [product.lower()]
        item_phrase = " ".join(ack_parts).strip() or "item"
        # Strip redundant leading prepositions ("for office work" -> "office work")
        item_phrase = re.sub(r"^(?:for|to|with)\s+", "", item_phrase, flags=re.IGNORECASE).strip()
        # Strip redundant embedded price / budget modifiers from item_phrase to prevent duplication
        item_phrase = re.sub(
            r"\b(?:under|below|less\s+than|at\s+most|over|above|at\s+least|around|budget|price)\s*[\$£€¥₹₩₽₪₫]?\s*\d+(?:\.\d+)?\b",
            "",
            item_phrase,
            flags=re.IGNORECASE,
        ).strip()
        item_phrase = re.sub(r"\s+", " ", item_phrase).strip()
        brand_val = str(known.get("brand") or "").strip()
        model_val = str(known.get("model") or "").strip()

        for id_val in (brand_val, model_val):
            if not id_val:
                continue
            # If the value is part of the user's workload / intended use clause,
            # it belongs to the purpose context and must not be prepended as a product brand
            if id_val == brand_val and intended_use and brand_val.lower() in intended_use.lower():
                continue
            escaped = re.escape(id_val)
            pattern = re.compile(rf"(?<![a-zA-Z0-9]){escaped}(?![a-zA-Z0-9])", re.IGNORECASE)
            if pattern.search(item_phrase):
                item_phrase = pattern.sub(lambda _: id_val, item_phrase)
            elif id_val == brand_val:
                item_phrase = f"{brand_val} {item_phrase}"

        use_clause = cls._clean_use_clause(item_phrase, intended_use)
        budget_clause = f" under ${int(budget)}" if isinstance(budget, (int, float)) and budget > 0 else ""
        article = "" if (not item_phrase or item_phrase.endswith("s")) else ("an " if item_phrase[:1].lower() in "aeiou" else "a ")

        # 1. Budget question (evidence-backed options only; otherwise open-ended)
        if primary.key == "budget":
            if primary.options:
                return (
                    f"What budget range would you like to stay within for {article}{item_phrase}? "
                    f"Based on prices in the current listings, options include {', '.join(primary.options[:3])}."
                )
            return f"What budget would you like to stay within for {article}{item_phrase}?"

        # 2. Universal contextual / intended-use question (product-independent, zero fixed examples)
        if primary.key in {"usage_context", "use_case"}:
            opts_hint = f" (such as {', '.join(primary.options[:3])})" if primary.options else ""
            if budget:
                return f"What will you mainly use this {item_phrase}{budget_clause} for{opts_hint}?"
            return f"How do you plan to use this {item_phrase} most{opts_hint}, and is there a budget limit you'd like to stay within?"

        # 3. Bundled 2-attribute question (e.g. subtype + comfort features, or size + fit scale)
        if second is not None:
            combined_opts: List[str] = []
            for g in (primary, second):
                for o in (g.options or [])[:2]:
                    if o not in combined_opts:
                        combined_opts.append(o)
            opts_hint = f" (such as {', '.join(combined_opts[:4])})" if combined_opts else ""
            if primary.tier == AttributeTier.OPTIONAL:
                return (
                    f"Before I search for your {item_phrase}{use_clause}{budget_clause}, do you have a preferred {primary.label.lower()} "
                    f"or {second.label.lower()}{opts_hint}, or would you like me to search now and decide the rest?"
                )
            if primary.key == "product_subtype":
                return (
                    f"For {article}{item_phrase}{use_clause}{budget_clause}, which specific type or style "
                    f"and {second.label.lower()} do you need{opts_hint}?"
                )
            return (
                f"What {primary.label.lower()} and {second.label.lower()} do you need for this {item_phrase}{use_clause}{budget_clause}{opts_hint}?"
            )

        # 4. Product Subtype / Type Disambiguation
        if primary.key == "product_subtype":
            clean_opts = [
                o for o in primary.options
                if not re.search(r"\b(?:ready[- ]to[- ]fly|rtf|bind[- ]and[- ]fly|bnf|bare[- ]tool|diy\s+kit|quadcopter|oem\b|bulk\s+pack|wholesale)\b", o, re.I)
            ]
            opts_hint = f" (for example: {', '.join(clean_opts[:3])})" if clean_opts else ""
            budget_ask = ", and what target budget or price range do you have in mind?" if not budget else ""
            core_q = f"For {article}{item_phrase}{use_clause}{budget_clause}, which specific type or style are you looking for{opts_hint}{budget_ask}"
            return core_q.rstrip("?") + "?"

        # 5. Compatibility / Fitment (universal, product-agnostic, grounded in discovered taxonomy aspect)
        if primary.key == "compatibility":
            aspect_label = (primary.taxonomy_aspect_name or primary.label or "model").strip().lower()
            if aspect_label in {"compatibility", "compatible", "fitment"}:
                aspect_label = "model or product line"
            if primary.options:
                opts_str = cls._format_constraint_value(primary.options[:4])
                return f"Which specific {aspect_label} should this {item_phrase} fit? Popular options on eBay include {opts_str}."
            return f"Which specific {aspect_label} should this {item_phrase} be compatible with?"

        # 6. Department / Target Audience natural phrasing
        if primary.key == "department":
            return f"Are you looking for Men's, Women's, or Unisex options for this {item_phrase}{use_clause}{budget_clause}?"

        # 7. General Discovered Attribute (Essential, High-Value, or Optional)
        opts_preview = ""
        if primary.options and len(primary.options) >= 2:
            if not primary.verified_by_taxonomy:
                opts_preview = f" Observed options include {', '.join(primary.options[:3])}."
            else:
                opts_preview = f" Options include {', '.join(primary.options[:3])}."

        if primary.tier == AttributeTier.OPTIONAL:
            return (
                f"Any preference on {primary.label.lower()} for your {item_phrase}{use_clause}{budget_clause}?"
                f"{opts_preview} You can also say 'skip' or 'you decide' to search right away."
            )

        budget_clause_ask = " and target budget" if (not budget and primary.tier == AttributeTier.HIGH_VALUE) else ""
        return f"What {primary.label.lower()}{budget_clause_ask} do you prefer for this {item_phrase}{use_clause}{budget_clause}?{opts_preview}"


def _count_meaningful_specifications(ctx: Dict[str, Any], attributes: Optional[List[DiscoveredAttribute]] = None) -> int:
    """Count distinct, non-implied user specifications dynamically without any hardcoded key list."""
    known = ctx.get("known") or {}
    p_low = str(ctx.get("product") or ctx.get("search_query") or "").lower()
    product_norm = _alnum_key(p_low)
    _ignored = {
        "product", "search_query", "subtype_resolved", "product_subtype",
        "budget", "budget_min", "budget_max", "price_min", "price_max", "currency", "exclusions",
    }
    _alias_groups = {
        "intended_use": "use_case",
        "usage_context": "use_case",
        "color": "finish",
        "material_detail": "material",
        "product_family": "model",
    }
    counted_canonical: set[str] = set()
    counted_values: set[str] = set()
    for k, v in known.items():
        if k in _ignored or v in (None, "", [], {}, "unresolved"):
            continue
        if _value_implied_by_product(v, product_norm):
            continue
        v_str = str(v).lower().strip()
        if v_str in counted_values:
            continue
        counted_values.add(v_str)
        canon_k = _alias_groups.get(k, _normalize_key(k))
        counted_canonical.add(canon_k)

    for ak, av in (ctx.get("aspects") or {}).items():
        if av in (None, "", [], {}):
            continue
        if _value_implied_by_product(av, product_norm):
            continue
        av_str = str(av[0] if isinstance(av, list) and av else av).lower().strip()
        if av_str in counted_values:
            continue
        counted_values.add(av_str)
        canon_ak = _alias_groups.get(_normalize_key(ak), _normalize_key(ak))
        if canon_ak not in _ignored:
            counted_canonical.add(canon_ak)

    if (
        ctx.get("subtype_resolved")
        and known.get("product_subtype") not in (None, "", "unresolved")
        and not _value_implied_by_product(known.get("product_subtype"), product_norm)
    ):
        counted_canonical.add("product_subtype")

    return len(counted_canonical)


def is_query_information_sufficient(
    ctx: Dict[str, Any],
    attributes: Optional[List[DiscoveredAttribute]] = None,
) -> bool:
    """
    Evaluates whether the extracted constraints provide sufficient discriminative power
    to bypass clarification interviews and execute direct catalog retrieval.
    Zero product or category hardcoding. Driven dynamically by taxonomy and information theory.
    """
    known = ctx.get("known") or {}
    product = str(ctx.get("product") or ctx.get("search_query") or "").lower()
    spec_text = str(ctx.get("spec_text") or "").lower()
    full_text = f"{product} {spec_text}".strip()

    # 1. Critical personal sizing check driven dynamically by discovered attributes & taxonomy:
    # If the category has an essential personal sizing aspect and the buyer has not specified it,
    # clarification is required.
    requires_personal_sizing = False
    if attributes:
        for a in attributes:
            if a.key in {"size", "shoe_size", "clothing_size", "apparel_size", "ring_size", "waist_size"} and a.tier == AttributeTier.ESSENTIAL:
                requires_personal_sizing = True
                break
    else:
        asp_dict = ctx.get("aspects") or {}
        if any(k in {"size", "shoe_size", "clothing_size"} for k in asp_dict):
            requires_personal_sizing = True

    if requires_personal_sizing and not (known.get("size") or known.get("shoe_size") or known.get("clothing_size") or known.get("ring_size")):
        return False



    # 2. Generic Alphanumeric Model / Part-Number Detection across all product domains
    # (e.g. T14, RTX3080, D850, F-150, 5000X, MS271, WH-1000XM4)
    has_model = bool(
        known.get("model")
        or known.get("mpn")
        or known.get("part_number")
        or (attributes and any(a.key in {"model", "mpn", "part_number"} and a.known_value for a in attributes))
        or re.search(r"\b(?:[A-Z]+[0-9]+[A-Za-z0-9\-]*|[0-9]+[A-Z]+[A-Za-z0-9\-]*|[A-Z0-9]+-[A-Z0-9]+)\b", full_text)
    )

    meaningful_specs = _count_meaningful_specifications(ctx, attributes)
    has_budget = bool(ctx.get("budget") or known.get("budget") or known.get("budget_max") or known.get("price") or ctx.get("price_max"))

    # Category-independent sufficiency logic:
    # A) Model / Part-number with at least 1 specification or budget: direct execution
    if has_model and (meaningful_specs >= 1 or has_budget):
        return True

    # B) >= 3 distinct verified specifications with budget or condition/brand
    if meaningful_specs >= 3 and (has_budget or known.get("condition") or known.get("brand")):
        return True

    # C) >= 2 distinct specifications with brand AND budget
    if meaningful_specs >= 2 and known.get("brand") and has_budget:
        return True

    return False


def evaluate_sufficiency(
    ctx: Dict[str, Any],
    attributes: Optional[List[DiscoveredAttribute]] = None,
    active_state: Optional[Dict[str, Any]] = None,
) -> SufficiencyResult:
    """
    Evaluates both Gate A (Search Sufficiency) and Gate B (Decision Sufficiency).
    Gate A: Allows early eBay catalog search even when customer specifies only high-level product.
    Gate B: Determines if critical requirements are met before giving final recommendation.
    """
    product = str(ctx.get("product") or ctx.get("search_query") or "").strip()
    known = ctx.get("known") or {}
    has_active_task = bool(active_state and (active_state.get("intent_id") or active_state.get("search_query")))

    # Gate A: Can search start immediately?
    can_search = bool(product or ctx.get("search_query") or known.get("brand") or known.get("model"))

    # Can active task be refined?
    can_refine = bool(has_active_task and (len(known) >= 1 or ctx.get("aspects")))

    # Gate B: Can we confidently recommend/shortlist without further clarification?
    is_sufficient = is_query_information_sufficient(ctx, attributes)

    # Missing critical requirements
    missing_crit: List[str] = []
    if attributes:
        for a in attributes:
            if a.tier == AttributeTier.ESSENTIAL and str(a.state or "").lower() not in {"answered", "declined", "delegated", "flexible", "resolved"}:
                missing_crit.append(a.key)

    can_recommend = is_sufficient and len(missing_crit) == 0

    return SufficiencyResult(
        can_search=can_search,
        can_refine=can_refine,
        can_recommend=can_recommend,
        missing_critical_requirements=missing_crit,
        next_best_question=missing_crit[0] if missing_crit else None,
        confidence=0.95 if can_recommend else (0.85 if can_search else 0.50),
    )




class InterviewReadinessGate:
    """Decoupled Interview Readiness Gate (Dialogue & Clarification Authority)."""

    @classmethod
    def evaluate(
        cls,
        query: str,
        active_state: Optional[Dict[str, Any]] = None,
        constraints: Optional[Dict[str, Any]] = None,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
        item_evidence: Optional[Dict[str, Any]] = None,
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
    ) -> InterviewReadinessDecision:
        ctx, attributes = DynamicAttributeDiscoverer.discover(
            query=query,
            active_state=active_state,
            constraints=constraints,
            taxonomy_aspects=taxonomy_aspects,
            item_evidence=item_evidence,
            category_id=category_id,
            category_name=category_name,
        )
        return cls.evaluate_with_context(ctx, attributes)

    @classmethod
    def evaluate_with_context(
        cls,
        ctx: Dict[str, Any],
        attributes: List[DiscoveredAttribute],
    ) -> InterviewReadinessDecision:
        directives = ctx["directives"]
        known = ctx["known"]

        missing_essential = [a.key for a in attributes if a.tier == AttributeTier.ESSENTIAL and a.state == "missing"]
        missing_high_value = [a.key for a in attributes if a.tier == AttributeTier.HIGH_VALUE and a.state == "missing"]
        if "use_case" in missing_high_value and "usage_context" not in missing_high_value:
            missing_high_value.append("usage_context")
        elif "usage_context" in missing_high_value and "use_case" not in missing_high_value:
            missing_high_value.append("use_case")
        missing_optional = [a.key for a in attributes if a.tier == AttributeTier.OPTIONAL and a.state == "missing"]

        specificity_count = _count_meaningful_specifications(ctx, attributes)

        user_wants_search_now = bool(directives.get("immediate_search") or directives.get("delegated"))
        user_skipped_optional = bool(directives.get("skip_optional") or directives.get("flexible"))

        # 1. Immediate search / delegation skips interview
        if user_wants_search_now and (ctx.get("product") or ctx.get("search_query")):
            return InterviewReadinessDecision(
                outcome=InterviewOutcome.NO_INTERVIEW,
                interview_needed=False,
                reason="User requested immediate or delegated search; interview waived.",
                confidence=0.90,
                next_question=None,
                missing_essential=missing_essential,
                missing_high_value=missing_high_value,
                missing_optional=missing_optional,
                asked_keys=ctx["asked_keys"],
                discovered_attributes=attributes,
            )

        # 1b. Information-Sufficiency Early Exit (zero interrogation on fully-specified search queries)
        if is_query_information_sufficient(ctx, attributes):
            return InterviewReadinessDecision(
                outcome=InterviewOutcome.NO_INTERVIEW,
                interview_needed=False,
                reason="Query is information-sufficient with high specification coverage; proceeding directly to search.",
                confidence=0.95,
                next_question=None,
                missing_essential=[],
                missing_high_value=[],
                missing_optional=[],
                asked_keys=ctx["asked_keys"],
                discovered_attributes=attributes,
            )

        # 2. Critical essential attributes require clarification
        critical_essential = [
            a.key for a in attributes
            if a.tier == AttributeTier.ESSENTIAL
            and a.state == "missing"
            and a.category in {AttributeCategory.CRITICAL_PERSONAL_FACT, AttributeCategory.BUYER_PREFERENCE}
        ]
        if critical_essential:
            q = AdaptiveQuestionSelector.select_next_question(ctx, attributes, include_optional=False)
            if q is not None:
                return InterviewReadinessDecision(
                    outcome=InterviewOutcome.ASK_CLARIFICATION,
                    interview_needed=True,
                    reason=f"Critical requirement(s) {', '.join(critical_essential)} unresolved; clarifying prevents irrelevant results.",
                    confidence=0.35,
                    next_question=q,
                    missing_essential=missing_essential,
                    missing_high_value=missing_high_value,
                    missing_optional=missing_optional,
                    asked_keys=ctx["asked_keys"],
                    discovered_attributes=attributes,
                )

        # 3. Critical high-value attributes (VoI: buyer preferences, not product facts)
        has_compat_answered = any(a.key == "compatibility" and a.state in ("answered", "known") for a in attributes)

        # If the user only answered budget from a bundled question and functional specificity is still 0,
        # the functional attribute was never answered and must be asked as a focused question.
        budget_only_answered = bool(
            specificity_count == 0
            and (known.get("budget") or ctx.get("budget"))
            and not (known.get("use_case") or known.get("intended_use") or ctx.get("subtype_resolved"))
            and not user_wants_search_now
        )

        critical_hv_to_ask = [
            a.key for a in attributes
            if a.tier == AttributeTier.HIGH_VALUE
            and a.category in {AttributeCategory.BUYER_PREFERENCE, AttributeCategory.CRITICAL_PERSONAL_FACT}
            and (a.state == "missing" or (budget_only_answered and a.state in {"declined", "flexible"}))
            and a.key != "budget"
        ]
        asked_set = set(ctx["asked_keys"])
        already_interviewed_for_context = bool(
            asked_set
            and (known.get("use_case") or known.get("intended_use") or known.get("capacity") or ctx.get("subtype_resolved"))
        )
        if not critical_hv_to_ask and "budget" in missing_high_value:
            if not has_compat_answered and specificity_count < 3 and not already_interviewed_for_context:
                critical_hv_to_ask = ["budget"]

        if budget_only_answered and critical_hv_to_ask:
            unasked_critical_hv = list(critical_hv_to_ask)
        else:
            unasked_critical_hv = [k for k in critical_hv_to_ask if k not in asked_set]

        has_budget = bool(known.get("budget") or ctx.get("budget"))
        effective_spec_count = specificity_count + (1 if (has_budget and (known.get("brand") or len(ctx.get("aspects") or {}) >= 1)) else 0)

        if unasked_critical_hv and effective_spec_count < 3:
            q = AdaptiveQuestionSelector.select_next_question(ctx, attributes, include_optional=False)
            if q is not None:
                return InterviewReadinessDecision(
                    outcome=InterviewOutcome.ASK_PREFERENCE,
                    interview_needed=True,
                    reason=f"High-value functional attribute(s) {', '.join(unasked_critical_hv)} would materially improve matching.",
                    confidence=0.52,
                    next_question=q,
                    missing_essential=missing_essential,
                    missing_high_value=missing_high_value,
                    missing_optional=missing_optional,
                    asked_keys=ctx["asked_keys"],
                    discovered_attributes=attributes,
                )

        # 4. Optional buyer preference
        unasked_optional = [
            a for a in attributes
            if a.tier == AttributeTier.OPTIONAL
            and a.category == AttributeCategory.BUYER_PREFERENCE
            and a.state == "missing"
            and a.key not in asked_set
            and a.impact_score >= 0.42
        ]
        has_answered_product_fact = any(
            a.category == AttributeCategory.PRODUCT_FACT
            and a.key != "product_subtype"
            and a.state == "answered"
            for a in attributes
        )
        already_gave_optional_or_model = bool(
            known.get("model")
            or known.get("finish")
            or known.get("color")
            or known.get("condition")
            or (known.get("brand") and specificity_count >= 3)
            or has_answered_product_fact
        )
        if (
            unasked_optional
            and not user_skipped_optional
            and ctx.get("asked_optional_count", 0) == 0
            and not already_gave_optional_or_model
            and specificity_count >= 1
        ):
            q = AdaptiveQuestionSelector.select_next_question(ctx, attributes, include_optional=True)
            if q is not None and q.tier == AttributeTier.OPTIONAL:
                return InterviewReadinessDecision(
                    outcome=InterviewOutcome.ASK_PREFERENCE,
                    interview_needed=True,
                    reason=f"Core criteria met; asking optional preference '{q.primary_key}' (user may skip or decide).",
                    confidence=0.78,
                    next_question=q,
                    missing_essential=[],
                    missing_high_value=missing_high_value,
                    missing_optional=missing_optional,
                    asked_keys=ctx["asked_keys"],
                    discovered_attributes=attributes,
                )

        return InterviewReadinessDecision(
            outcome=InterviewOutcome.NO_INTERVIEW,
            interview_needed=False,
            reason="Interview completed or criteria sufficiently specified.",
            confidence=0.92,
            next_question=None,
            missing_essential=missing_essential,
            missing_high_value=missing_high_value,
            missing_optional=missing_optional,
            asked_keys=ctx["asked_keys"],
            discovered_attributes=attributes,
        )


class SearchReadinessGate:
    """Decoupled Search Readiness Gate (Browse API Execution Authority)."""

    @classmethod
    def evaluate(
        cls,
        query: str,
        active_state: Optional[Dict[str, Any]] = None,
        constraints: Optional[Dict[str, Any]] = None,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
        item_evidence: Optional[Dict[str, Any]] = None,
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
        interview_decision: Optional[InterviewReadinessDecision] = None,
    ) -> SearchGateDecision:
        ctx, attributes = DynamicAttributeDiscoverer.discover(
            query=query,
            active_state=active_state,
            constraints=constraints,
            taxonomy_aspects=taxonomy_aspects,
            item_evidence=item_evidence,
            category_id=category_id,
            category_name=category_name,
        )
        if interview_decision is None:
            interview_decision = InterviewReadinessGate.evaluate_with_context(ctx, attributes)
        return cls.evaluate_with_context(ctx, attributes, interview_decision)

    @classmethod
    def evaluate_with_context(
        cls,
        ctx: Dict[str, Any],
        attributes: List[DiscoveredAttribute],
        interview_decision: InterviewReadinessDecision,
    ) -> SearchGateDecision:
        directives = ctx["directives"]
        product_present = bool(ctx.get("product") or ctx.get("search_query"))
        user_wants_search_now = bool(directives.get("immediate_search") or directives.get("delegated"))
        missing_essential = interview_decision.missing_essential
        missing_high_value = interview_decision.missing_high_value

        p_low = str(ctx.get("product") or ctx.get("search_query") or "").lower()
        non_budget_hv_missing = [k for k in missing_high_value if k != "budget"]

        specificity_count = _count_meaningful_specifications(ctx, attributes)
        attr_label_map = {a.key: a.label.lower() for a in attributes}

        def _human_labels(keys_list: List[str]) -> str:
            labels = []
            for k in keys_list[:3]:
                lbl = attr_label_map.get(k, k.replace("_", " "))
                lbl = re.sub(r"\s*\(.*?\)", "", lbl).strip()
                if lbl and lbl not in labels:
                    labels.append(lbl)
            return ", ".join(labels) or "some optional preferences"

        # Universal Subtype Ambiguity Guard: defer search when an ESSENTIAL product_subtype disambiguation is unresolved
        has_unresolved_subtype = bool(
            not ctx.get("subtype_resolved")
            and (
                ctx.get("product_subtype") == "unresolved"
                or ctx.get("category_ambiguous")
                or any(a.key == "product_subtype" and a.tier == AttributeTier.ESSENTIAL and a.state == "missing" for a in attributes)
            )
        )
        if has_unresolved_subtype:
            if not user_wants_search_now and interview_decision.outcome == InterviewOutcome.ASK_CLARIFICATION:
                return SearchGateDecision(
                    outcome=SearchOutcome.DEFER_SEARCH,
                    search_allowed=False,
                    reason=f"Product subtype for '{p_low}' is unresolved; deferring search to prevent harvesting irrelevant categories.",
                    confidence=0.30,
                    query=p_low,
                    defer_reason="subtype_ambiguity",
                )

        if not product_present:
            return SearchGateDecision(
                outcome=SearchOutcome.DEFER_SEARCH,
                search_allowed=False,
                reason="No product category or search query identified.",
                confidence=0.0,
                defer_reason="missing_product",
            )

        if user_wants_search_now:
            if directives.get("immediate_search"):
                should_warn_uncertainty = bool(missing_essential or (non_budget_hv_missing and specificity_count < 3))
            else:
                should_warn_uncertainty = bool(missing_essential)
            if should_warn_uncertainty:
                unspec_internal = ", ".join(missing_essential or non_budget_hv_missing)
                unspec_human = _human_labels(missing_essential or non_budget_hv_missing)
                return SearchGateDecision(
                    outcome=SearchOutcome.SEARCH_WITH_UNCERTAINTY,
                    search_allowed=True,
                    reason=f"User requested immediate search while {unspec_internal} remain unspecified; preserving unknown attributes without inventing defaults.",
                    confidence=0.65,
                    query=p_low,
                    uncertainty_disclosure=f"Searching without unstated {unspec_human}; results may include approximate or unverified matches.",
                )
            return SearchGateDecision(
                outcome=SearchOutcome.SEARCH_READY,
                search_allowed=True,
                reason="User requested immediate search with sufficient criteria.",
                confidence=0.92,
                query=p_low,
            )

        if interview_decision.outcome == InterviewOutcome.ASK_CLARIFICATION:
            if (missing_essential or has_unresolved_subtype) and not user_wants_search_now:
                return SearchGateDecision(
                    outcome=SearchOutcome.DEFER_SEARCH,
                    search_allowed=False,
                    reason=f"Search deferred pending essential requirement clarification ({interview_decision.reason}).",
                    confidence=0.40,
                    query=p_low,
                    defer_reason="clarification_pending",
                )
            unspec_internal = ", ".join(missing_high_value) if missing_high_value else "preferences"
            unspec_human = _human_labels(missing_high_value)
            return SearchGateDecision(
                outcome=SearchOutcome.SEARCH_WITH_UNCERTAINTY,
                search_allowed=True,
                reason=f"Actionable product '{p_low}' identified; retrieving live marketplace inventory while clarifying ({unspec_internal}).",
                confidence=0.70,
                query=p_low,
                uncertainty_disclosure=f"Searching available options for '{p_low}' while clarifying preferences ({unspec_human}).",
            )

        if interview_decision.outcome == InterviewOutcome.ASK_PREFERENCE:
            unspec_internal = ", ".join(missing_high_value) if missing_high_value else "preferences"
            unspec_human = _human_labels(missing_high_value)
            return SearchGateDecision(
                outcome=SearchOutcome.SEARCH_WITH_UNCERTAINTY,
                search_allowed=True,
                reason=f"Actionable product '{p_low}' identified; retrieving live marketplace inventory while collecting preferences ({unspec_internal}).",
                confidence=0.75,
                query=p_low,
                uncertainty_disclosure=f"Searching available options for '{p_low}' while preserving unstated preferences ({unspec_human}).",
            )

        # Check if high-value attributes were skipped/flexible
        skipped_hv = [
            a.key for a in attributes
            if a.tier == AttributeTier.HIGH_VALUE and a.key != "budget" and a.state in {"declined", "flexible"}
        ]
        if skipped_hv and specificity_count < 3:
            unspec_internal = ", ".join(skipped_hv)
            unspec_human = _human_labels(skipped_hv)
            return SearchGateDecision(
                outcome=SearchOutcome.SEARCH_WITH_UNCERTAINTY,
                search_allowed=True,
                reason=f"Proceeding while preserving skipped/unconfirmed attribute(s): {unspec_internal}.",
                confidence=0.72,
                query=p_low,
                uncertainty_disclosure=f"Proceeding without confirmed preferences for {unspec_human}; approximate matches will be labeled clearly.",
            )

        return SearchGateDecision(
            outcome=SearchOutcome.SEARCH_READY,
            search_allowed=True,
            reason="Shopping objective and material constraints are sufficiently clear for verified search.",
            confidence=0.94,
            query=p_low,
        )


class RecommendationReadinessGate:
    """
    Decoupled 4-Pillar Candidate Evidence Gate.

    Cardinal Invariant:
    Neither budget completion nor interview completion authorizes a confident recommendation.
    Recommendation authorization is strictly decoupled and requires retrieved candidates to pass
    the 4-Pillar scorecard:
      1. Subtype Compatibility & Intent Matching
      2. Filter AST Compliance (3-valued logic)
      3. Semantic Price Compliance (hard ceiling or continuous Gaussian elastic window)
      4. Authoritative Evidence Completeness (price, condition, seller, stock, core specs)
    """

    _PILLAR_HUMAN_LABELS: Dict[str, str] = {
        "pillar1_subtype_compatibility": "product type compatibility",
        "pillar2_filter_ast": "requested specification details",
        "pillar3_price_compliance": "price details",
        "pillar4_evidence_completeness": "complete seller or listing details",
    }

    @classmethod
    def evaluate(
        cls,
        candidates: List[Dict[str, Any]],
        constraints: Optional[Dict[str, Any]] = None,
    ) -> RecommendationReadinessDecision:
        from artemis.ebay.validator import ItemValidator

        c = constraints or {}
        if not candidates:
            return RecommendationReadinessDecision(
                outcome=RecommendationOutcome.PIVOT_TO_OPTIONS,
                recommendation_allowed=False,
                reason="No candidate listings retrieved from marketplace to evaluate.",
                confidence=0.0,
                uncertainty_disclosure="No candidate listings found matching your search.",
            )

        fully_verified = []
        tentative = []
        rejected = []
        scorecards = []

        for item in candidates:
            item_scorecard = (item.get("validation") or {}).get("scorecard") or item.get("_scorecard")
            if not item_scorecard or "four_pillars" not in item_scorecard:
                _, _, item_scorecard = ItemValidator.validate_item(item, c)
            
            scorecards.append(item_scorecard)
            fp = item_scorecard.get("four_pillars") or {}

            p1_stat = fp.get("pillar1_subtype_compatibility", {}).get("status")
            p2_stat = fp.get("pillar2_filter_ast", {}).get("status")
            p3_stat = fp.get("pillar3_price_compliance", {}).get("status")
            p4_stat = fp.get("pillar4_evidence_completeness", {}).get("status")

            if fp.get("all_pillars_passed"):
                fully_verified.append(item)
            elif p1_stat == "fail" or p2_stat == "fail" or p3_stat == "fail" or p4_stat == "fail":
                rejected.append(item)
            else:
                # No hard failure, but 1 or more pillars have status "unknown"
                tentative.append(item)

        # Decoupled permission: If upstream readiness determined recommendation is not yet authorized
        # (e.g. broad query without budget or specifications stated, and not delegated),
        # return TENTATIVE_RECOMMENDATION (recommendation_allowed=False) to provide consultative guidance.
        # But missing OPTIONAL personalization (frame material, style, color, budget) must NOT block
        # recommending verified matching items when the user has provided an actionable objective / functional purpose.
        has_essential_blocker = bool(
            c.get("subtype_unresolved")
            or c.get("product_subtype") == "unresolved"
            or c.get("critical_essential_missing")
        )
        # Brand alone MUST NEVER bypass broad-query protection or authorize a confident recommendation.
        _non_brand_aspects = {
            k: v for k, v in (c.get("aspect_filters") or {}).items()
            if str(k).strip().lower() != "brand" and v not in (None, "", [], {})
        }
        _non_brand_reqs = [
            r for r in (c.get("requirements") or [])
            if not (isinstance(r, dict) and str(r.get("field") or r.get("name") or "").strip().lower() in {"brand", "product"})
        ]
        is_completely_unspecified_broad_query = bool(
            c.get("recommendation_allowed") is False
            and not c.get("explicit_functional_purpose")
            and not c.get("budget")
            and not c.get("price_max")
            and not _non_brand_aspects
            and not _non_brand_reqs
        )
        # Also block recommendation on brand-only broad queries even when upstream didn't pre-set recommendation_allowed=False
        is_brand_only_broad_query = bool(
            not c.get("explicit_functional_purpose")
            and not c.get("use_case")
            and not c.get("intended_use")
            and not c.get("budget")
            and not c.get("price_max")
            and not _non_brand_aspects
            and not _non_brand_reqs
            and not c.get("delegated")
            and bool(c.get("brand") or (c.get("aspect_filters") or {}).get("Brand"))
        )
        if has_essential_blocker or is_brand_only_broad_query:
            top_pick = fully_verified[0] if fully_verified else (tentative[0] if tentative else None)
            return RecommendationReadinessDecision(
                outcome=RecommendationOutcome.TENTATIVE_RECOMMENDATION,
                recommendation_allowed=False,
                reason="Candidate items discovered from live marketplace, but final recommendation is deferred until essential requirements are clarified.",
                confidence=0.70,
                candidate_scorecards=scorecards,
                fully_verified_candidates=fully_verified,
                tentative_candidates=tentative,
                rejected_candidates=rejected,
                top_candidate=top_pick,
                uncertainty_disclosure=None,
            )
        elif is_completely_unspecified_broad_query:
            top_pick = fully_verified[0] if fully_verified else (tentative[0] if tentative else None)
            return RecommendationReadinessDecision(
                outcome=RecommendationOutcome.TENTATIVE_RECOMMENDATION,
                recommendation_allowed=False,
                reason="Candidate items discovered from live marketplace, but final recommendation is deferred until user clarifies preferences/budget.",
                confidence=0.75,
                candidate_scorecards=scorecards,
                fully_verified_candidates=fully_verified,
                tentative_candidates=tentative,
                rejected_candidates=rejected,
                top_candidate=top_pick,
                uncertainty_disclosure=None,
            )

        if fully_verified:
            top_pick = fully_verified[0]
            return RecommendationReadinessDecision(
                outcome=RecommendationOutcome.CONFIDENT_RECOMMENDATION,
                recommendation_allowed=True,
                reason=f"Found {len(fully_verified)} candidate(s) fully verified across all 4 Pillars.",
                confidence=0.95,
                candidate_scorecards=scorecards,
                fully_verified_candidates=fully_verified,
                tentative_candidates=tentative,
                rejected_candidates=rejected,
                top_candidate=top_pick,
                uncertainty_disclosure=None,
            )

        if tentative:
            top_tentative = tentative[0]
            top_sc = (top_tentative.get("validation") or {}).get("scorecard") or {}
            top_fp = top_sc.get("four_pillars") or {}
            unk_pillars = [k for k, v in top_fp.items() if isinstance(v, dict) and v.get("status") == "unknown"]
            human_unk = [cls._PILLAR_HUMAN_LABELS.get(k, "some listing specifications") for k in unk_pillars]
            unk_desc = ", ".join(dict.fromkeys(human_unk)) or "some specifications"
            disclosure = f"Found options matching your general criteria, but {unk_desc} could not be independently verified from listing details."
            
            is_delegated = bool(
                c.get("delegated")
                or c.get("user_delegated")
                or is_delegation_value(c.get("raw_query") or "")
                or is_delegation_value(c.get("last_user_input") or "")
            )
            has_purpose_and_progress = bool(
                (c.get("use_case") or c.get("intended_use"))
                and (
                    int(c.get("preference_discovery_turns") or 0) >= 1
                    or _non_brand_aspects
                    or c.get("conditions")
                    or c.get("price_max")
                    or c.get("quality_discovery_asked")
                )
            )
            can_recommend = is_delegated or bool(c.get("explicit_functional_purpose")) or has_purpose_and_progress
            outcome = RecommendationOutcome.CONFIDENT_RECOMMENDATION if is_delegated else RecommendationOutcome.TENTATIVE_RECOMMENDATION
            return RecommendationReadinessDecision(
                outcome=outcome,
                recommendation_allowed=can_recommend,
                reason=f"Found {len(tentative)} candidate(s) matching criteria{' with user delegation' if is_delegated else f' ({len(unk_pillars)} unverified specifications)'}.",
                confidence=0.85 if is_delegated else 0.60,
                candidate_scorecards=scorecards,
                fully_verified_candidates=[],
                tentative_candidates=tentative,
                rejected_candidates=rejected,
                top_candidate=top_tentative,
                uncertainty_disclosure=None if is_delegated else disclosure,
            )

        return RecommendationReadinessDecision(
            outcome=RecommendationOutcome.PIVOT_TO_OPTIONS,
            recommendation_allowed=False,
            reason=f"All {len(candidates)} candidate(s) failed 4-Pillar validation constraints.",
            confidence=0.10,
            candidate_scorecards=scorecards,
            fully_verified_candidates=[],
            tentative_candidates=[],
            rejected_candidates=rejected,
            top_candidate=None,
            uncertainty_disclosure="None of the discovered listings satisfied all mandatory requirements.",
        )


class SearchReadinessPolicy:
    """Category-independent readiness decision policy orchestrating decoupled gates."""

    InterviewGate = InterviewReadinessGate
    SearchGate = SearchReadinessGate
    RecommendationGate = RecommendationReadinessGate

    @classmethod
    def evaluate(
        cls,
        query: str,
        active_state: Optional[Dict[str, Any]] = None,
        constraints: Optional[Dict[str, Any]] = None,
        taxonomy_aspects: Optional[List[Dict[str, Any]]] = None,
        item_evidence: Optional[Dict[str, Any]] = None,
        category_id: Optional[str] = None,
        category_name: Optional[str] = None,
    ) -> SearchReadinessDecision:
        """Evaluate whether a turn should clarify, ask an optional preference, search ready, or search with uncertainty."""
        ctx, attributes = DynamicAttributeDiscoverer.discover(
            query=query,
            active_state=active_state,
            constraints=constraints,
            taxonomy_aspects=taxonomy_aspects,
            item_evidence=item_evidence,
            category_id=category_id,
            category_name=category_name,
        )
        interview_dec = InterviewReadinessGate.evaluate_with_context(ctx, attributes)
        search_dec = SearchReadinessGate.evaluate_with_context(ctx, attributes, interview_dec)

        # Evaluate candidate recommendation readiness if candidate items are supplied
        candidate_items = []
        if isinstance(item_evidence, dict):
            candidate_items = item_evidence.get("items") or item_evidence.get("candidates") or []

        if candidate_items:
            rec_dec = RecommendationReadinessGate.evaluate(candidate_items, constraints)
            can_recommend = rec_dec.recommendation_allowed
            if can_recommend and not interview_dec.missing_essential and interview_dec.outcome in (InterviewOutcome.ASK_PREFERENCE, InterviewOutcome.ASK_CLARIFICATION):
                interview_dec = InterviewReadinessDecision(
                    outcome=InterviewOutcome.NO_INTERVIEW,
                    interview_needed=False,
                    reason="Candidate evidence already supports recommendation; questionnaires skipped.",
                    confidence=0.95,
                    next_question=None,
                    missing_essential=[],
                    missing_high_value=[],
                    missing_optional=interview_dec.missing_optional,
                    asked_keys=ctx["asked_keys"],
                    discovered_attributes=attributes,
                )
                search_dec = SearchGateDecision(
                    outcome=SearchOutcome.SEARCH_READY,
                    search_allowed=True,
                    reason="Candidate items verified from marketplace evidence.",
                    confidence=0.95,
                    query=ctx.get("product") or "",
                )
        else:
            directives = ctx["directives"]
            known = ctx["known"]
            if interview_dec.outcome == InterviewOutcome.ASK_CLARIFICATION:
                can_recommend = False
            elif known.get("subtype_resolved") is False or known.get("product_subtype") == "unresolved":
                can_recommend = bool(directives.get("delegated") or directives.get("immediate_search"))
            else:
                specificity_count = _count_meaningful_specifications(ctx, attributes)
                has_detailed_spec = bool(
                    (specificity_count >= 2 and (known.get("model") or known.get("brand")))
                    or specificity_count >= 3
                    or len(ctx.get("aspects") or {}) >= 3
                )
                can_recommend = bool(
                    directives.get("delegated")
                    or specificity_count >= 2
                    or has_detailed_spec
                    or (known.get("brand") and known.get("budget"))
                    or (known.get("model"))
                    or (
                        known.get("product_subtype")
                        and known.get("subtype_resolved")
                        and str(known.get("product_subtype")).strip().lower() != str(known.get("product") or "").strip().lower()
                    )
                )

        # Map to unified SearchReadinessOutcome for backward compatibility
        if interview_dec.outcome == InterviewOutcome.ASK_CLARIFICATION:
            legacy_outcome = SearchReadinessOutcome.ASK_CLARIFICATION
            legacy_action = "ASK_CLARIFICATION"
        elif interview_dec.outcome == InterviewOutcome.ASK_PREFERENCE:
            legacy_outcome = SearchReadinessOutcome.ASK_PREFERENCE
            legacy_action = "ASK_CLARIFICATION"
        elif search_dec.outcome == SearchOutcome.SEARCH_WITH_UNCERTAINTY:
            legacy_outcome = SearchReadinessOutcome.SEARCH_WITH_UNCERTAINTY
            legacy_action = "SEARCH_PRODUCTS"
        else:
            legacy_outcome = SearchReadinessOutcome.SEARCH_READY
            legacy_action = "SEARCH_PRODUCTS"

        reason = (
            interview_dec.reason
            if interview_dec.interview_needed
            else search_dec.reason
        )

        return SearchReadinessDecision(
            outcome=legacy_outcome,
            search_allowed=search_dec.search_allowed,
            interview_needed=interview_dec.interview_needed,
            recommendation_allowed=can_recommend,
            legacy_action=legacy_action,
            reason=reason,
            confidence=interview_dec.confidence if interview_dec.interview_needed else search_dec.confidence,
            discovered_attributes=attributes,
            missing_essential=interview_dec.missing_essential,
            missing_high_value=interview_dec.missing_high_value,
            missing_optional=interview_dec.missing_optional,
            unknown_preserved=[
                a.key for a in attributes
                if a.tier in {AttributeTier.ESSENTIAL, AttributeTier.HIGH_VALUE} and a.state in {"missing", "declined", "delegated", "flexible"}
            ],
            asked_keys=ctx["asked_keys"],
            known_requirements=ctx["known"],
            next_question=interview_dec.next_question,
            uncertainty_disclosure=search_dec.uncertainty_disclosure,
            user_directives=ctx["directives"],
        )

    @classmethod
    def evaluate_interview(cls, *args, **kwargs) -> InterviewReadinessDecision:
        return InterviewReadinessGate.evaluate(*args, **kwargs)

    @classmethod
    def evaluate_search(cls, *args, **kwargs) -> SearchGateDecision:
        return SearchReadinessGate.evaluate(*args, **kwargs)

    @classmethod
    def evaluate_recommendation(cls, *args, **kwargs) -> RecommendationReadinessDecision:
        return RecommendationReadinessGate.evaluate(*args, **kwargs)
