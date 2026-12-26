"""
Universal Declarative Filter Engine (UDFE).
Single Source of Truth (SSOT) for filter definitions, morphological pattern matching,
product query sanitization, Browse API parameter compilation, and mobile URL generation.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
import re

@dataclass
class DeclarativeFilter:
    id: str                                         # Canonical field name, e.g. 'search_in_description'
    ui_label: str                                   # Human/UI label, e.g. 'Search in Description'
    patterns: List[str]                             # Morphological regex patterns (stemmed, case-insensitive)
    api_filter: Optional[str] = None                # eBay Browse API filter string, e.g. 'searchInDescription:true'
    mobile_param: Optional[Tuple[str, str]] = None  # Mobile URL param pair, e.g. ('LH_TitleDesc', '1')
    native_drawer_path: Optional[str] = None        # Native UI drawer menu label
    is_deep_link_native: bool = False               # If True, applied via deep-link URL; bypass root drawer hunt
    is_boolean_toggle: bool = True                  # Standard boolean switch toggle
    priority: int = 10                              # Priority for pattern stripping (higher = stripped earlier)


# ==============================================================================
# DECLARATIVE FILTER REGISTRY (Single Source of Truth)
# ==============================================================================

REGISTRY: Dict[str, DeclarativeFilter] = {
    "search_in_description": DeclarativeFilter(
        id="search_in_description",
        ui_label="Search in Description",
        is_deep_link_native=False,
        patterns=[
            r"\b(?:search(?:ing|es)?\s*(?:in|the|by|through)?\s*descriptions?|in\s*descriptions?|with\s*descriptions?|by\s*searching\s*descriptions?(?:\s*too)?)\b",
            r"\b(?:include\s*descriptions?|search\s*descriptions?)\b",
        ],
        api_filter="searchInDescription:true",
        mobile_param=("LH_TitleDesc", "1"),
        native_drawer_path="Search in Description",
        priority=20,
    ),
    "benefits_charity": DeclarativeFilter(
        id="benefits_charity",
        ui_label="Benefits Charity",
        is_deep_link_native=False,
        patterns=[
            r"\b(?:(?:eligible\s+)?for\s+(?:the\s+)?benefits?\s+of\s+charity|benefits?\s*(?:of\s*)?charity|support(?:ing)?\s*charity|charity)\b",
            r"\b(?:benefits?\s+to\s+charity|for\s+charity)\b",
        ],
        api_filter="charityOnly:true",
        mobile_param=("LH_Charity", "1"),
        native_drawer_path="Benefits Charity",
        priority=20,
    ),
    "sold_items": DeclarativeFilter(
        id="sold_items",
        ui_label="Sold Items",
        is_deep_link_native=False,
        patterns=[
            r"\b(?:recently\s+)?sold(?:\s+(?:items?|listings?))?\b",
            r"\bthat\s+are\s+sold\b",
        ],
        api_filter=None,  # Handled locally / Browse API doesn't have sold filter, mobile URL does
        mobile_param=("LH_Sold", "1"),
        native_drawer_path="Sold Items",
        priority=15,
    ),
    "completed_items": DeclarativeFilter(
        id="completed_items",
        ui_label="Completed Items",
        is_deep_link_native=False,
        patterns=[
            r"\bcompleted(?:\s+(?:items?|listings?))?\b",
            r"\bthat\s+are\s+completed\b",
        ],
        api_filter=None,
        mobile_param=("LH_Complete", "1"),
        native_drawer_path="Completed Items",
        priority=15,
    ),
    "psa_vault": DeclarativeFilter(
        id="psa_vault",
        ui_label="PSA Vault",
        patterns=[
            r"\b(?:eligible\s+for\s+(?:the\s+)?(?:psa\s*)?vault|psa\s*vault|ebay\s*vault|vault\s*eligible|eligible\s+for\s+vault|\bpsa\b|\bvault\b)\b",
        ],
        api_filter=None,
        mobile_param=None,
        native_drawer_path="PSA Vault",
        priority=25,
    ),
    "free_shipping": DeclarativeFilter(
        id="free_shipping",
        ui_label="Free Shipping",
        patterns=[
            r"\b(?:with\s+)?(?:free\s+shipping|free\s+delivery)\b",
        ],
        api_filter="maxDeliveryCost:0",
        mobile_param=("LH_FS", "1"),
        native_drawer_path="Free Shipping",
        is_deep_link_native=True,  # Bypass root drawer toggle search
        priority=20,
    ),
    "free_returns": DeclarativeFilter(
        id="free_returns",
        ui_label="Free Returns",
        patterns=[
            r"\b(?:with\s+)?(?:free\s+returns?|free\s+return\s+policy)\b",
        ],
        api_filter=None,
        mobile_param=("LH_FR", "1"),
        native_drawer_path="Free Returns",
        is_deep_link_native=False,  # Bypass root drawer; do NOT flip returns_accepted
        priority=20,
    ),
    "returns_accepted": DeclarativeFilter(
        id="returns_accepted",
        ui_label="Returns Accepted",
        is_deep_link_native=False,
        patterns=[
            r"\b(?:returns?\s*(?:are\s*)?accepted|accepts?\s*returns?|return\s*policy)\b",
            r"\b(?:where\s+returns\s+are\s+accepted|that\s+accept\s+returns)\b",
        ],
        api_filter="returnsAccepted:true",
        mobile_param=("LH_RA", "1"),
        native_drawer_path="Returns Accepted",
        priority=15,
    ),
    "authorized_seller": DeclarativeFilter(
        id="authorized_seller",
        ui_label="Authorized Seller",
        patterns=[
            r"\b(?:authorized\s*sellers?|official\s*sellers?|authorized\s*dealers?)\b",
        ],
        # Top-rated seller status is not proof that the seller is
        # manufacturer-authorized. Never silently rewrite user intent.
        api_filter=None,
        mobile_param=("LH_AS", "1"),
        native_drawer_path="Authorized Seller",
        priority=15,
    ),
    "deals_and_savings": DeclarativeFilter(
        id="deals_and_savings",
        ui_label="Deals & Savings",
        is_deep_link_native=False,
        patterns=[
            r"\b(?:deals?\s*(?:&|and)\s*savings?|sale\s*items?|on\s*sale|with\s*deals?|discounted)\b",
        ],
        api_filter=None,
        mobile_param=("LH_Deals", "1"),
        native_drawer_path="Deals & Savings",
        priority=15,
    ),
    "sale_items": DeclarativeFilter(
        id="sale_items",
        ui_label="Sale Items",
        patterns=[
            r"\b(?:sale\s*items?|on\s*sale)\b",
        ],
        api_filter=None,
        mobile_param=("LH_Sale", "1"),
        native_drawer_path="Deals & Savings",
        priority=15,
    ),
    "listed_as_lots": DeclarativeFilter(
        id="listed_as_lots",
        ui_label="Listed as Lots",
        patterns=[
            r"\b(?:listed\s*as\s*lots?|lots?\s*only|sold\s*in\s*lots?|as\s*lots?)\b",
        ],
        api_filter=None,
        mobile_param=("LH_Lots", "1"),
        native_drawer_path="Listed as Lots",
        priority=15,
    ),
}


class DeclarativeFilterEngine:
    """Universal Declarative Filter Engine."""

    @classmethod
    def get_filter(cls, filter_id: str) -> Optional[DeclarativeFilter]:
        return REGISTRY.get(filter_id)

    @classmethod
    def all_filters(cls) -> List[DeclarativeFilter]:
        return list(REGISTRY.values())

    @classmethod
    def detect_filters(cls, text: str) -> Dict[str, Any]:
        """
        Detects all registered filters from user utterance using morphological patterns.
        Handles negative polarity ('without', 'exclude', 'no', 'turn off') gracefully.
        """
        if not text:
            return {}
        q = text.lower()
        results: Dict[str, Any] = {}

        for filter_def in cls.all_filters():
            fid = filter_def.id
            is_matched = False
            for pat in filter_def.patterns:
                # Check for explicit negation first
                stripped_pat = re.sub(r"^\\b", "", pat)
                neg_pat = r"\b(?:turn\s+off|disable|without|exclude|no)\s+(?:the\s+)?" + stripped_pat
                if re.search(neg_pat, q, flags=re.I):
                    results[fid] = False
                    is_matched = True
                    break
                elif re.search(pat, q, flags=re.I):
                    results[fid] = True
                    is_matched = True
                    break
            if not is_matched:
                # Retain None rather than falsely setting False
                pass

        # Handle specific inter-dependencies:
        # 1. 'free returns' requested must NOT set 'returns_accepted=True' unless explicitly requested
        if results.get("free_returns"):
            returns_accepted_explicit = any(
                re.search(pat, q, flags=re.I) for pat in REGISTRY["returns_accepted"].patterns
            )
            if not returns_accepted_explicit:
                results["returns_accepted"] = None

        return results

    @classmethod
    def enrich_product_query(cls, cleaned: str, original: str) -> str:
        """
        Compound Product Preservation Guard:
        Prevents over-stripping product queries to bare single nouns (e.g. 'monitors')
        by restoring core product descriptors (e.g. 'Curved', 'Gaming', 'Wireless', 'Mirrorless', 'Digital').
        """
        if not cleaned or not original:
            return cleaned

        orig_low = original.lower()
        cleaned_low = cleaned.lower()

        MODIFIERS = [
            "Curved", "Gaming", "Wireless", "Bluetooth", "Mirrorless", "DSLR",
            "Desktop", "Mechanical", "External", "Direct Drive", "Dutch", "Digital", "Studio"
        ]

        GENERIC_BARE_NOUNS = {
            "monitor", "monitors", "laptop", "laptops", "pc", "pcs", "desktop", "desktops",
            "camera", "cameras", "headphone", "headphones", "earbuds", "earbud", "speaker", "speakers",
            "keyboard", "keyboards", "drive", "drives", "oven", "ovens", "turntable", "turntables",
            "receiver", "receivers", "tv", "tvs", "wheel", "wheels", "piano", "pianos"
        }

        words = cleaned.split()
        has_bare_noun = any(w.lower() in GENERIC_BARE_NOUNS for w in words)

        if has_bare_noun:
            missing_mods = []
            for mod in MODIFIERS:
                mod_low = mod.lower()
                if re.search(r"\b" + re.escape(mod_low) + r"\b", orig_low) and not re.search(r"\b" + re.escape(mod_low) + r"\b", cleaned_low):
                    missing_mods.append(mod)

            if missing_mods:
                mod_str = " ".join(missing_mods)
                brand_match = re.match(r"^([A-Za-z0-9\-]+)\s+(.+)$", cleaned)
                if brand_match and brand_match.group(1).lower() not in GENERIC_BARE_NOUNS:
                    lead = brand_match.group(1)
                    rest = brand_match.group(2)
                    cleaned = f"{lead} {mod_str} {rest}"
                else:
                    cleaned = f"{mod_str} {cleaned}"

        # Preserve residential 'home' context on polysemous nouns like 'window' or 'door'
        # so 'window for my home' never degrades into bare 'window' (automotive / OS / well cover).
        if cleaned_low in {"window", "windows", "door", "doors"} and re.search(
            r"\b(home|house|bedroom|living\s+room|kitchen|bathroom|basement|residential)\b", orig_low
        ):
            if "home" not in cleaned_low:
                cleaned = f"home {cleaned}"

        return " ".join(cleaned.split()).strip()

    @classmethod
    def clean_product_query(cls, text: str, original_query: str = None) -> str:
        """
        Universal Query Sanitizer:
        Strips all registered filter tokens, relative clauses, boundary prepositions,
        and action fillers, guaranteeing that ZERO filter clauses bleed into search query.
        """
        if not text:
            return ""
        q = text.strip()

        # 1. Strip leading action, question, and polite starter phrases
        q = re.sub(
            r"^(?:actually\s+|now\s+|instead\s+|okay\s+|ok\s+|please\s+|well\s+|how\s+about\s+|what\s+about\s+|let\'s\s+(?:look\s+for|find|see)\s+|switch\s+to\s+|change\s+to\s+)+",
            "",
            q,
            flags=re.I
        )
        q = re.sub(
            r"^(?:(?:can|could|would)\s+(?:you\s+)?(?:please\s+)?(?:help\s+(?:me\s+)?(?:to\s+)?)?(?:recommend|suggest|find(?:\s+me)?|show(?:\s+me)?|get(?:\s+me)?)\s+(?:me\s+)?(?:some\s+|a\s+|an\s+)?(?:good|great|reliable|decent|affordable|top|best)?\s*|"
            r"i(?:'m|\s+am)\s+looking\s+for\s+(?:some\s+|a\s+|an\s+)?(?:good|great|reliable|decent|affordable|top|best)?\s*|"
            r"i\s+need\s+(?:some\s+|a\s+|an\s+)?(?:good|great|reliable|decent|affordable|top|best)?\s*|"
            r"suggest\s+(?:some\s+|a\s+|an\s+)?(?:good|great|reliable|decent|affordable|top|best)?\s*|"
            r"recommend\s+(?:some\s+|a\s+|an\s+)?(?:good|great|reliable|decent|affordable|top|best)?\s*|"
            r"what\s+(?:is|are)\s+(?:some\s+|a\s+)?(?:good|great|reliable|decent|best)\s*|"
            r"help\s+me\s+find\s+(?:some\s+|a\s+|an\s+)?(?:good|great|reliable|decent|affordable|top|best)?\s*|"
            r"please\s+|find\s+me\s+|find\s+|show\s+me\s+|show\s+|search\s+for\s+|search\s+|get\s+me\s+|get\s+|i\s+want\s+to\s+buy\s+|i\s+want\s+to\s+purchase\s+|i\s+want\s+|open\s+|view\s+)+",
            "",
            q,
            flags=re.I
        )

        # 1A. Relative clauses & functional/environmental qualifiers
        # e.g. "adidas shoes that are comfortable in winter" -> "adidas shoes"
        # e.g. "laptop suitable for programming" -> "laptop"
        q = re.sub(r"\s+\b(?:that|which)\s+(?:are|is|were|was)\s+.+$", "", q, flags=re.I)
        q = re.sub(r"\s+\b(?:suitable|ideal|designed|optimized|fit|good|great|best)\s+for\s+.+$", "", q, flags=re.I)
        q = re.sub(r"\s+\b(?:comfortable|comfy)\s+(?:in|for|during)\s+.+$", "", q, flags=re.I)
        q = re.sub(r"\s+\b(?:in|during)\s+(?:the\s+)?(?:winter|summer|spring|fall|autumn|(?:extreme(?:ly)?\s+)?(?:cold|hot|warm|freezing|wet|dry|rainy|snowy)(?:\s+weather|\s+conditions)?|rain|snow|cold|heat)\b.*$", "", q, flags=re.I)

        # 1B. Check accessory compatibility - preserve host device/vehicle model for targeted search (e.g. 'case for iPhone 15' -> 'case iPhone 15')
        acc_pat = r"\b(phone\s+case|case|cover|screen\s+protector|charger|cable|battery|camera\s+lens|lens|strap|mount|tripod|bag|sleeve|skin|dock|remote|parts?|filter)\b\s+for\s+(?:(?:my|our|your|the|a|an)\s+)?([a-z0-9\s\-]+?)(?=\s+(?:under|below|\$|\d+\s*dollars?)|[,.;!?]|$)"
        m_acc = re.search(acc_pat, q, re.I)
        if m_acc:
            q = re.sub(acc_pat, r"\1 \2", q, flags=re.I)
        else:
            # Strip trailing conversational questions, suggestions, and generic use-case / environmental phrases
            q = re.sub(
                r"\s*[,.]?\s*\b(?:"
                r"(?:please\s+)?(?:suggest|suugest|recommend|find(?:\s+me)?|show(?:\s+me)?|get(?:\s+me)?)\s+(?:some\s+|a\s+|an\s+)?(?:(?:good|great|reliable|decent|affordable|cheaper|cheapest|best|more\s+affordable|and|&|or)\s*)*(?:products?|options?|deals?|models?|alternatives?|items?)|"
                r"suggest\s+some\s+good\s+options?|"
                r"what\s+do\s+you\s+recommend\??|"
                r"any\s+recommendations\??|"
                r"what\s+are\s+my\s+options\??|"
                r"for\s+(?:my\s+|our\s+|the\s+|a\s+|an\s+)?(?:"
                r"winter|summer|spring|fall|autumn|(?:extreme(?:ly)?\s+)?(?:cold|hot|warm|freezing|wet|dry|rainy|snowy)(?:\s+weather|\s+conditions)?|"
                r"mountain\s+hiking|hiking|travelling|travel|walking|long\s+(?:working\s+)?hours|working\s+hours|"
                r"computer\s+science(?:\s+(?:college\s+work|coursework|studies|study|work))?|"
                r"cs\s+(?:coursework|work|studies)|"
                r"programming(?:\s+and\s+(?:software\s+development|university|college|academic))?|"
                r"coding|software\s+development|"
                r"trail\s+running|"
                r"gaming(?:\s+and\s+video\s+editing)?|"
                r"video\s+editing|photo\s+editing|graphic\s+design|"
                r"everyday\s+use|home\s+use|home(?:\s+office)?|office(?:\s+use|\s+work|\s+tasks)?|"
                r"daily\s+use|personal\s+use|work|school(?:\s+work)?|college(?:\s+work)?|university(?:\s+work)?|"
                r"students?|study(?:ing)?|coursework|academic\s+work|photography|browsing)"
                r")\b.*$",
                "",
                q,
                flags=re.I
            )
            # Strip possessive contextual prepositional tail (e.g. 'Aluminium Mirror for my house Door')
            # only when a concrete non-empty phrase precedes 'for'.
            m_poss_pp = re.search(
                r"\s+\bfor\s+(?:my|our|your|their|his|her)\s+[a-z0-9\s\-']+?(?=\s+(?:under|below|above|over|around|with|without|excluding|except)\b|[,.;!?]|$)",
                q,
                flags=re.I,
            )
            if m_poss_pp and q[:m_poss_pp.start()].strip():
                q = (q[:m_poss_pp.start()] + " " + q[m_poss_pp.end():]).strip()

        # 1B. Strip location phrases (e.g. 'from Pakistan', 'shipping to Canada')
        from backend.filters.location_compiler import LocationCompiler
        q = LocationCompiler.clean_location_clauses(q)
        q = re.sub(r"\b(?:available\s+through|available\s+via|through|via)\s+(?:auction\s+or\s+buy\s+it\s+now|buy\s+it\s+now\s+or\s+auction)\b", " ", q, flags=re.I)

        NON_MONETARY_UNITS = (
            r"(?:pieces?|pcs|parts?|bricks?|keys?|channels?|ch|hours?|hrs?|watts?|w|volts?|v|"
            r"hz|khz|mhz|ghz|mp|megapixels?|kb|mb|gb|tb|in|inch|inches|\"|cm|mm|m|kg|g|lbs?|pounds?|"
            r"oz|ounces?|scale|gen|generation|core|cores|threads?|ports?|bays?|fans?|slots?)"
        )

        CURRENCY_SYM = r"[\$£€¥₹₩₽₪₫]"
        CURRENCY_TOKENS = r"(?:dollars?|bucks?|usd|eur|euros?|gbp|pounds?|aud|cad|jpy|yen|inr|rupees?|pkr|krw|won|rub|rubles?|ils|shekels?|vnd|dong|chf|francs?|brl|mxn|pesos?|pln|sek)"

        # 1C. Strip price clauses with strict currency anchors and non-monetary unit protection
        q = re.sub(
            rf"\b(?:between|from)\s*{CURRENCY_SYM}?\s*\d+(?:\.\d{{2}})?\s*(?:and|to|-|–)\s*{CURRENCY_SYM}?\s*\d+(?:\.\d{{2}})?(?:\s*{CURRENCY_TOKENS})?\b",
            " ",
            q,
            flags=re.I
        )
        q = re.sub(
            rf"\b(?:under|below|less\s+than|<|above|over|more\s+than|>)\s*{CURRENCY_SYM}\s*\d+(?:\.\d{{2}})?(?:\s*{CURRENCY_TOKENS})?\b",
            " ",
            q,
            flags=re.I
        )
        q = re.sub(
            rf"\b(?:under|below|less\s+than|<|above|over|more\s+than|>)\s*\d+(?:\.\d{{2}})?\s*{CURRENCY_TOKENS}\b",
            " ",
            q,
            flags=re.I
        )
        q = re.sub(rf"{CURRENCY_SYM}\s*\d+(?:\.\d{{2}})?\b", " ", q)
        q = re.sub(
            r"\b(?:price|budget)\s*(?:under|below|less\s+than|above|over|more\s+than|is|of|max|min)?\s*[:=]?\s*\d+(?:\.\d{2})?\b(?!\s*" + NON_MONETARY_UNITS + r"\b)",
            " ",
            q,
            flags=re.I
        )

        # 1D. Strip relative price/rating pivot phrases (e.g. 'cheaper ones', 'the cheaper one', 'cheapest option', 'lowest price', 'rated wise')
        q = re.sub(
            r"\b(?:the\s+)?(?:cheaper|cheapest|lowest\s*priced?|lower\s*price|more\s+affordable|affordable|budget|expensive|priciest)\s*(?:ones?|options?|deals?|items?|models?|alternatives?)?\b",
            " ",
            q,
            flags=re.I
        )
        q = re.sub(
            r"\b(?:highest\s*rated|top\s*rated|best\s*rated|rated\s*wise|rating\s*wise)\s*(?:ones?|options?|deals?|items?|models?|alternatives?)?\b",
            " ",
            q,
            flags=re.I
        )

        # 2. Strip all registered filter patterns (sorted by priority descending)
        sorted_filters = sorted(cls.all_filters(), key=lambda f: f.priority, reverse=True)
        for filter_def in sorted_filters:
            for pat in filter_def.patterns:
                q = re.sub(pat, " ", q, flags=re.I)

        # 3. Strip trailing relative clauses and connectors only when they introduce metadata or filter qualifiers,
        # but PRESERVE product specifications (e.g. 'with 4K resolution', 'with 120Hz', 'with 24MP', 'with over 2000 pieces')
        rel_pat = (
            r"\b(?:"
            r"that\s+(?:are|is)\s+(?:available|eligible|sold|completed|discounted|new|used|refurbished)|"
            r"which\s+(?:are|is)\s+(?:available|eligible|sold|completed|discounted|new|used|refurbished)|"
            r"where\s+(?:there\s+is|it\s+has)|"
            r"with\s+(?:free\s+shipping|free\s+returns?|free\s+delivery|returns?\s+accepted|deals?\s*(?:&|and)\s*savings?|best\s+offer)|"
            r"without\s+(?:refurbished|shipping\s+cost|delivery\s+fees?)|"
            r"eligible\s+for\s+(?:the\s+)?(?:psa\s*)?vault|"
            r"eligible\s+for\s+(?:the\s+)?benefits?\s+of\s+charity|"
            r"by\s+(?:searching|checking)\s+descriptions?"
            r")\b.*$"
        )
        q = re.sub(rel_pat, "", q, flags=re.I)

        # 4. Strip conversational technical spec clauses that belong in aspect_filters rather than search bar
        spec_clauses = [
            r"\brated\s+\d+\s*(?:w|watt|watts?)\b",
            r"\b(?:and\s+)?80\s+plus\s+(?:gold|platinum|bronze|titanium|silver)\b",
            r"\bfrom\s+\d{4}(?:\s+to\s+now)?\b",
            r"\b(?:in\s+)?\d+:\d+\s+scale\b",
            r"\b(?:with\s+)?over\s+\d+\s+pieces\b",
            r"\b(?:with\s+)?\d+(?:\.\d+)?(?:-inch|\"|\s*in)\s*(?:woofers?|subwoofers?|drivers?|speakers?|screen|size)?\b",
            r"\b(?:and\s+)?\d+p\s+resolution\b",
            r"\b(?:and\s+)?(?:4k|8k)\s+resolution\b",
            r"\b(?:and\s+)?steamer\b",
            r"\b(?:and\s+)?time\s+period(?:\s+from\s+\d{4}(?:\s+to\s+now)?)?\b",
            r"\bcontrast\s+ratio\s+\S+\b",
            r"\b(?:and\s+)?[A-G]\s+energy\s+star\b",
            r"\b(?:with\s+)?\d+\s*hz(?:\s+refresh\s+rate)?\b",
            r"\b(?:with\s+)?\d+\s*(?:weighted\s+|semi[- ]?weighted\s+|hammer\s+action\s+)?keys\b",
            r"\bwith\s+hdr10(?:\s+and\s+dolby\s+vision)?\b",
            r"\bwith\s+dolby\s+vision\b",
            r"\b(?:in\s+)?(?:10|9\.?5|9|8)\s*(?:by|/|out\s+of)\s*10(?:\s+condition)?\b",
            r"\b(?:in\s+)?(?:mint|like\s+new|almost\s+new|near\s+new|scratchless|flawless|pristine|good|clean|decent|working)\s+condition\b",
            r"\b(?:in\s+)?(?:mint|scratchless|flawless|pristine)\b",
            r"\b(?:grade\s*a\+?|a\+\s*condition)\b",
        ]
        for sp in spec_clauses:
            q = re.sub(sp, " ", q, flags=re.I)

        # 4B. Aggressive extraction clause stripping (RAM, SSD, Storage, Condition, Specs)
        q = re.sub(r"\b(?:in\s+)?(?:refurbished|seller\s+refurbished|certified\s+refurbished|brand\s+new|new|used|pre-owned|preowned|open\s+box|mint|like\s+new|almost\s+new|near\s+new|scratchless|flawless|pristine|good|clean|decent|working)\s*(?:condition)?\b", " ", q, flags=re.I)
        q = re.sub(r"\b(?:with\s+|and\s+)?\d+\s*(?:gb|tb|mb)\s*(?:gpu|vram|graphics|ram|memory|ddr\d?)?\b", " ", q, flags=re.I)
        q = re.sub(r"\b(?:with\s+|and\s+)?\d+\s*(?:gb|tb)\s*(?:ssd|nvme|hdd|storage|hard\s+drive|solid\s+state\s+drive)\b", " ", q, flags=re.I)
        q = re.sub(r"\b\d+\s*(?:gb|tb)\b", " ", q, flags=re.I)
        q = re.sub(r"\b(?:ssd|nvme|hdd|storage|hard\s+drive|ram|memory|gpu|vram|graphics)\b", " ", q, flags=re.I)
        q = re.sub(r"\bfor\s+(?:college|university|school|work|gaming|travel(?:l?ing)?|home|office|everyday\s+use|browsing|streaming|programming|coding)\b", " ", q, flags=re.I)

        # 4C. Strip punctuation, preserving ratio colon/slash in scales like 1:64 or 1/64
        q = re.sub(r"(?<!\d)[:/](?!\d)", " ", q)
        q = re.sub(r"[-–—\\|;:,]", " ", q)
        q = re.sub(r"\b(?:too|also|as\s+well)\b", " ", q, flags=re.I)
        q = re.sub(r"\b(?:with|and|in|under|for|at|of)\b", " ", q, flags=re.I)

        # 4D. Strip corporate entity/store suffixes that degrade catalog search
        q = re.sub(r"\b(?:company|co\b(?!\s*operation)|inc\b|corp\b|corporation|store\b(?!\s*display)|official\s+store)\b", " ", q, flags=re.I)

        # 4E. Colloquial HVAC expansion (AC -> air conditioner), guarded against electrical/brand terms
        if not re.search(r"\b(?:ac\s+(?:adapter|charger|power|cord|cable|delco|voltage|motor|dc)|ac/dc)\b", q, flags=re.I):
            q = re.sub(r"\b(?:ac|a/c)\b", "air conditioner", q, flags=re.I)

        q = " ".join(q.split()).strip(" ?!.,;")

        q = re.sub(r"\b(?:with|and|in|rated|from|under)\b\s*$", "", q, flags=re.I)
        q = re.sub(r"^\s*\b(?:with|and|in|rated|from|under|a|an|the|some)\b\s*", "", q, flags=re.I)
        q = " ".join(q.split()).strip(" ?!.,;")
        orig = original_query or text
        q = cls.enrich_product_query(q, orig)
        return q

    @classmethod
    def compile_api_filters(cls, constraints: Dict[str, Any]) -> List[str]:
        """
        Returns Browse API filter strings for all enabled registered filters.
        """
        parts: List[str] = []
        for fid, fdef in REGISTRY.items():
            if fdef.api_filter and constraints.get(fid) is True:
                parts.append(fdef.api_filter)
        return parts

    @classmethod
    def compile_mobile_params(cls, constraints: Dict[str, Any]) -> List[Tuple[str, str]]:
        """
        Returns mobile URL query parameter tuples for all enabled registered filters.
        """
        params: List[Tuple[str, str]] = []
        for fid, fdef in REGISTRY.items():
            if fdef.mobile_param and constraints.get(fid) is True:
                params.append(fdef.mobile_param)
        # Handle compound sold + complete for eBay mobile
        if constraints.get("sold_items") and ("LH_Complete", "1") not in params:
            params.append(("LH_Complete", "1"))
        return params

    @classmethod
    def is_deep_link_native(cls, filter_name: str) -> bool:
        """
        Checks if a filter is native to deep-link URL (e.g. free_shipping, free_returns)
        and should bypass drawer hunt.
        """
        fdef = REGISTRY.get(filter_name)
        return bool(fdef and fdef.is_deep_link_native)
