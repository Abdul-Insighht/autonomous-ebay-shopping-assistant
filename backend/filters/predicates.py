"""Three-valued predicates over attributed listing evidence, with exact operators."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import re

from backend.domain.contracts import Fact, PredicateGroup, PredicateVerdict, Requirement


def field_key(value):
    return re.sub(r"[\s_-]+", "", value).casefold()


# Units are dimensioned. Decimal and binary capacities are never conflated.
UNITS = {
    "mm": ("length", Decimal("0.001")), "cm": ("length", Decimal("0.01")),
    "m": ("length", Decimal(1)), "inch": ("length", Decimal("0.0254")),
    "inches": ("length", Decimal("0.0254")), "in": ("length", Decimal("0.0254")),
    "ft": ("length", Decimal("0.3048")), "feet": ("length", Decimal("0.3048")),
    "kg": ("mass", Decimal(1)), "g": ("mass", Decimal("0.001")),
    "lb": ("mass", Decimal("0.45359237")), "lbs": ("mass", Decimal("0.45359237")),
    "oz": ("mass", Decimal("0.028349523125")),
    "ml": ("volume", Decimal("0.001")), "l": ("volume", Decimal(1)),
    "hz": ("frequency", Decimal(1)), "khz": ("frequency", Decimal("1000")),
    "mhz": ("frequency", Decimal("1000000")), "ghz": ("frequency", Decimal("1000000000")),
    "w": ("power", Decimal(1)), "watt": ("power", Decimal(1)), "watts": ("power", Decimal(1)),
    "mb": ("bytes", Decimal(10) ** 6),
    "gb": ("bytes", Decimal(10) ** 9), "tb": ("bytes", Decimal(10) ** 12),
    "mib": ("bytes", Decimal(2) ** 20), "gib": ("bytes", Decimal(2) ** 30),
    "tib": ("bytes", Decimal(2) ** 40),
}

CURRENCIES = {
    "$": "USD", "usd": "USD", "dollar": "USD", "dollars": "USD", "bucks": "USD",
    "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR",
    "£": "GBP", "gbp": "GBP", "pound": "GBP", "pounds": "GBP",
    "cad": "CAD", "c$": "CAD",
    "aud": "AUD", "a$": "AUD",
    "jpy": "JPY", "¥": "JPY", "yen": "JPY",
    "inr": "INR", "₹": "INR", "rupee": "INR", "rupees": "INR",
    "pkr": "PKR", "rs": "PKR", "rs.": "PKR",
    "cny": "CNY", "rmb": "CNY", "yuan": "CNY",
    "krw": "KRW", "₩": "KRW", "won": "KRW",
    "rub": "RUB", "₽": "RUB", "ruble": "RUB", "rubles": "RUB",
    "ils": "ILS", "₪": "ILS", "shekel": "ILS", "shekels": "ILS",
    "vnd": "VND", "₫": "VND", "dong": "VND",
    "chf": "CHF", "franc": "CHF", "francs": "CHF",
    "brl": "BRL", "r$": "BRL", "real": "BRL", "reais": "BRL",
    "mxn": "MXN", "peso": "MXN", "pesos": "MXN",
    "pln": "PLN", "zloty": "PLN", "zł": "PLN",
    "sek": "SEK", "krona": "SEK", "kr": "SEK",
}


def scalar(value, unit):
    if isinstance(value, bool):
        return "bool", value
    if isinstance(value, str):
        cleaned = re.sub(r"^\s*([$€£¥₹₩₽₪₫])\s*", r"\1", value)
        quantity = re.fullmatch(r"\s*([$€£¥₹₩₽₪₫])?\s*(-?\d+(?:\.\d+)?)\s*([A-Za-z$€£¥₹₩₽₪₫]+)?\s*", cleaned)
        if quantity:
            lead_sym, value, embedded = quantity.groups()
            curr_sym = lead_sym or embedded
            if curr_sym and unit and curr_sym.casefold() != unit.casefold():
                # Allow matching equivalent currency symbols e.g. $ and USD
                if CURRENCIES.get(curr_sym.casefold()) != CURRENCIES.get(unit.casefold()):
                    raise ValueError("Conflicting units")
            unit = curr_sym or unit
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("Nonfinite quantity")
    except InvalidOperation:
        if unit:
            return "text:" + unit.casefold(), str(value).strip().casefold()
        return "text", str(value).strip().casefold()
    if unit:
        u_clean = str(unit).casefold().strip()
        if u_clean in CURRENCIES:
            return "currency:" + CURRENCIES[u_clean], number
        dimension, scale = UNITS.get(u_clean, (u_clean, Decimal(1)))
        return dimension, number * scale
    return "number", number


def compare(actual, expected, operator, unit, fact_unit):
    left = scalar(actual, fact_unit)
    right = scalar(expected, unit)
    if left[0] != right[0]:
        is_left_curr = left[0].startswith("currency:")
        is_right_curr = right[0].startswith("currency:")
        if (is_left_curr and right[0] == "number") or (is_right_curr and left[0] == "number"):
            pass
        else:
            return None
    if operator in {"lt", "lte", "gt", "gte"} and not isinstance(left[1], Decimal):
        return None

    def _is_eq(l, r):
        if l == r:
            return True
        if isinstance(l, str) and isinstance(r, str):
            l_low, r_low = l.casefold(), r.casefold()
            if ("refurb" in r_low and "refurb" in l_low) or ("used" in r_low and "used" in l_low) or ("new" in r_low and "new" in l_low):
                return True
            if r_low in l_low or l_low in r_low:
                return True
        return False

    return {"eq": lambda: _is_eq(left[1], right[1]), "neq": lambda: not _is_eq(left[1], right[1]),
            "lt": lambda: left[1] < right[1], "lte": lambda: left[1] <= right[1],
            "gt": lambda: left[1] > right[1], "gte": lambda: left[1] >= right[1]}[operator]()


def evaluate(requirement, facts, *, now=None):
    now = now or datetime.now(timezone.utc)
    if isinstance(requirement, PredicateGroup):
        children = [evaluate(child, facts, now=now) for child in requirement.members]
        statuses = [child["verdict"] for child in children]
        if requirement.operator == "AND":
            verdict = "CONTRADICTION" if "CONTRADICTION" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "MATCH"
        else:
            verdict = "MATCH" if "MATCH" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "CONTRADICTION"
        return {"operator": requirement.operator, "verdict": verdict, "members": children}
    eligible = [f for f in facts if field_key(f.field) == field_key(requirement.field)
                and f.source != "offline" and (f.expires_at is None or f.expires_at.replace(tzinfo=f.expires_at.tzinfo or timezone.utc) > now)]
    eligible = [f for f in eligible if (not requirement.system or f.system == requirement.system)
                and (not requirement.qualifier or f.qualifier == requirement.qualifier)]
    outcomes = []
    used = []
    for fact in eligible:
        values = fact.value if isinstance(fact.value, (list, tuple)) else [fact.value]
        fact_outcomes = []
        for value in values:
            try:
                op, expected = requirement.operator, requirement.value
                if op in {"in", "not_in"}:
                    checks = [compare(value, e, "eq", requirement.unit, fact.unit) for e in expected]
                    match = True if True in checks else None if None in checks else False
                    answer = None if match is None else not match if op == "not_in" else match
                elif op == "between":
                    checks = [compare(value, expected[0], "gte", requirement.unit, fact.unit),
                              compare(value, expected[1], "lte", requirement.unit, fact.unit)]
                    answer = False if False in checks else None if None in checks else True
                else:
                    answer = compare(value, expected, op, requirement.unit, fact.unit)
            except (ValueError, TypeError, InvalidOperation):
                answer = None
            fact_outcomes.append(answer)
        # Values within one explicitly multi-valued fact are alternatives for a
        # positive predicate. Separate facts can still contradict each other.
        if requirement.operator in {"neq", "not_in"}:
            outcome = False if False in fact_outcomes else None if not fact_outcomes or None in fact_outcomes else True
        else:
            outcome = True if True in fact_outcomes else None if not fact_outcomes or None in fact_outcomes else False
        outcomes.append(outcome)
        used.append(fact.fact_id)
    if not outcomes or all(v is None for v in outcomes):
        verdict, reason = "UNKNOWN", "MISSING_OR_INCOMPATIBLE_EVIDENCE"
    elif requirement.operator in {"neq", "not_in"} and False in outcomes:
        verdict, reason = "CONTRADICTION", "EXCLUDED_VALUE_OBSERVED"
    elif True in outcomes and False in outcomes:
        verdict, reason = "UNKNOWN", "CONFLICTING_EVIDENCE"
    elif None in outcomes:
        verdict, reason = "UNKNOWN", "INCOMPLETE_EVIDENCE"
    elif all(outcomes):
        verdict, reason = "MATCH", "PREDICATE_SATISFIED"
    else:
        verdict, reason = "CONTRADICTION", "PREDICATE_NOT_SATISFIED"
    return PredicateVerdict(requirement_id=requirement.requirement_id, verdict=verdict,
                            fact_ids=tuple(dict.fromkeys(used)), reason_code=reason).model_dump(mode="json")


def listing_facts(item):
    """Only explicit API attributes; never infer RAM/storage from model names."""
    facts = []
    listing_id = item.get("itemId")
    variation_id = (
        item.get("variationId")
        or (item.get("_variation_identity") or {}).get("variation_id")
        or (listing_id.split("|")[2] if listing_id and listing_id.startswith("v1|") and len(listing_id.split("|")) >= 3 and listing_id.split("|")[2] not in {"", "0"} else None)
    )
    marketplace = item.get("marketplace") or item.get("marketplaceId") or "EBAY_US"
    reference = listing_id or item.get("snapshot_id") or "unidentified-listing"

    def add(field, value, path, unit=None, source="listing_api"):
        if value is None:
            return
        identity = hashlib.sha256(f"{marketplace}:{reference}:{variation_id or 'none'}:{path}:{value}".encode()).hexdigest()
        facts.append(Fact(fact_id=identity, field=field, value=value, unit=unit,
                          source=source, source_reference=f"{reference}#{path}",
                          listing_id=listing_id, observed_at=datetime.now(timezone.utc)))

    aspects = item.get("aspects")
    if isinstance(aspects, dict):
        for name, value in aspects.items():
            if isinstance(name, str) and name:
                add(name, value, f"aspects/{name}", source="listing_api")
    for i, observation in enumerate(item.get("_prior_aspect_observations") or []):
        if isinstance(observation, dict) and isinstance(observation.get("name"), str):
            src = observation.get("source")
            valid_src = src if src in {"listing_api", "seller_title", "seller_description", "device", "reference", "offline"} else "listing_api"
            add(observation["name"], observation.get("value"), f"prior_aspect_observations/{i}", source=valid_src)
    for i, aspect in enumerate(item.get("localizedAspects") or []):
        if isinstance(aspect, dict) and aspect.get("name"):
            add(aspect["name"], aspect.get("value"), f"localizedAspects/{i}", source="listing_api")
    for i, vaspect in enumerate(item.get("variationAspects") or []):
        if isinstance(vaspect, dict) and vaspect.get("name"):
            add(vaspect["name"], vaspect.get("value"), f"variationAspects/{i}", source="listing_api")
    price = item.get("price") or {}
    if isinstance(price, dict):
        add("price", price.get("value"), "price/value", price.get("currency"), source="listing_api")
    add("condition", item.get("condition"), "condition", source="listing_api")
    add("condition_id", item.get("conditionId"), "conditionId", source="listing_api")
    if item.get("brand"):
        add("brand", item.get("brand"), "brand", source="listing_api")
    if item.get("title"):
        add("keyword", item.get("title"), "title", source="seller_title")
    add("seller", (item.get("seller") or {}).get("username"), "seller/username", source="listing_api")
    add("item_location", (item.get("itemLocation") or {}).get("country"), "itemLocation/country", source="listing_api")
    add("returns_accepted", (item.get("returnTerms") or {}).get("returnsAccepted"), "returnTerms/returnsAccepted", source="listing_api")
    return facts


def evaluate_listing(item, requirements):
    facts = listing_facts(item)
    valid_fields = set(Requirement.model_fields.keys())
    predicates = []
    for r in requirements:
        if isinstance(r, (Requirement, PredicateGroup)):
            predicates.append(r)
        elif isinstance(r, dict):
            if "members" in r:
                try:
                    predicates.append(PredicateGroup.model_validate(r))
                except Exception:
                    pass
            else:
                clean_r = {k: v for k, v in r.items() if k in valid_fields}
                if not clean_r.get("requirement_id") and clean_r.get("id"):
                    clean_r["requirement_id"] = str(clean_r["id"])
                if not clean_r.get("source_text") and clean_r.get("value") is not None:
                    clean_r["source_text"] = str(clean_r["value"])
                try:
                    predicates.append(Requirement.model_validate(clean_r))
                except Exception:
                    pass
    return [evaluate(r, facts) for r in predicates if not isinstance(r, Requirement) or r.strength == "hard"]
