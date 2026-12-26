import re
from typing import Any, Dict, List, Optional
from artemis.core.logger import get_logger

logger = get_logger("multi_turn_merger")

class MultiTurnMerger:
    """FR-5: Multi-Turn Conversational Shopping & Intent Engine.
    Manages conversational turns across any shopping category:
    1. Search & Suggestions (presents options, asks user preference without auto-opening)
    2. Selection & Opening ('I want this one', 'Open the first one')
    3. Add to Cart ('Add to cart', 'Put in cart')
    4. Buy / Checkout ('Buy it', 'Checkout') with HITL sign-in & credential check
    5. Cart Inspection ('View cart', 'Show my cart')
    6. Contextual Refinement ('make it 256GB', 'under $500', 'in blue')
    """

    # 1. View Cart
    VIEW_CART_PATTERNS = [
        r"\b(view|show|open|check|see)\s+(me\s+)?(my\s+)?(the\s+)?(shopping\s+)?cart\b",
        r"\b(what('s|\s+is)\s+in\s+(my\s+)?(shopping\s+)?cart)\b",
        r"\b(items?\s+in\s+(my\s+)?(shopping\s+)?cart|my\s+cart\s+items?)\b",
        r"^(my\s+)?(shopping\s+)?cart$",
    ]

    # 2. Select & Open Item (User chooses which deal to view)
    SELECT_OPEN_PATTERNS = [
        r"\b(?:i\s+want|want|choose|pick|take|get|like)\s+(?:this|that|the|it|one)\b",
        r"^(?:this|that|it)(?:\s+(?:one|item))?$",
        r"^(?:the\s+)?(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|top)(?:\s+(?:one|item|option|deal))?$",
        r"\b(i\s+want\s+(this|that|the|it|one))\b",
        r"\b(i\s+like\s+(this|that|the|it|one))\b",
        r"\b(open\s+(the\s+)?(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(st|nd|rd|th)?|top|this|that|it|deal|product|option|item\s*\d+))\b",
        r"\b(show\s+(me\s+)?(the\s+)?(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(st|nd|rd|th)?|top|this|that|it))\b",
        r"\b(this\s+one|that\s+one|(the\s+)?(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(st|nd|rd|th)?|top)\s+(one|item|option|deal|product))\b",
        r"^(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|1st|2nd|3rd|4th|5th|6th|7th|8th|9th|10th|\d+)(\s+(one|item|option|deal|product))?$",
        r"\b(take\s+(this|that|(the\s+)?(first|second|third|\d+(st|nd|rd|th)?)))\b",
        r"\b(let'?s\s+(check|see|open|view|look\s*at)\s+(the\s+)?(first|second|third|fourth|fifth|\d+(st|nd|rd|th)?|this|that|deal|option))\b",
        r"\b(check\s+(the\s+)?(first|second|third|fourth|fifth|\d+(st|nd|rd|th)?|top|this|that|option|deal))\b",
        r"\b(open|show|view|select|take|choose|pick)\s+(?:me\s+)?(?:the\s+)?([a-zA-Z0-9\s]+?)\s+(?:one|listing|model|option|deal|product|version)\b",
        r"\b(open|show|view|select|take|choose|pick)\s+(?:me\s+)?(?:the\s+)?(cheaper|cheapest|most\s*expensive|priciest)\s+(one|deal|item|model|listing)\b",
        r"\b(open|show|view|select|take|choose|pick)\s+(?:the\s+)?(product|item|one)\s+(below|under|above|next\s*to)\s+(?:the\s+)?[a-zA-Z0-9\s]+\b",
        r"\b(open|show|view|select|take|choose|pick)\s+(?:the\s+)?(item|product|one)\s+(?:shown\s+)?on\s+(?:my\s+)?(?:current\s+)?(?:ebay\s+)?(?:page|screen)\b",
        r"\b(open|show|view|select|take|choose|pick)\s+(?:the\s+)?(one\s+i\s+(?:just\s+)?asked\s+about|this\s+one|that\s+item)\b",
        r"\b(open|show|view|select|take|choose|pick)\s+(the|this|that)\s+([a-zA-Z0-9\-]+)\s*(?:one|item|option|deal|listing|model|product)?\b",
        r"\b(open|show|view|select|take|choose|pick)\s+([a-zA-Z0-9\-]+)\s+(one|listing|deal|option|model)\b",
        r"\b(the\s+([a-zA-Z0-9\-]+)\s*(?:one|option|deal|item))\b",
        r"\b(the\s+(?:black|blue|white|silver|gold|red|green|grey|gray|pink|purple|yellow|orange|brown)\s*(?:one|item|option|deal)?)\b",
        r"\b(the\s+(?:cheaper|cheapest|most\s*expensive|priciest)\s*(?:one|option|deal))\b",
        r"\b(open|show|view|select|take|choose|pick)\s+(?:the\s+)?(?:item|product|one)\s+with\s+[a-zA-Z0-9\s]+\b",
        r"\b(open|show|view|select|take|choose|pick)\s+(?:the\s+)?(first|second|third|fourth|fifth|1st|2nd|3rd|4th|\d+)\s+([a-zA-Z]+)\b",
        r"\bopen\s+(?:the\s+)?([a-zA-Z0-9\-]+)\s+[a-zA-Z0-9\s]+\b",
        r"\b(open|show|view|select|take|choose|pick)\s+(this|that|it)(\s+one)?\b",
        r"^(the\s+)?(cheaper|cheapest|most\s*expensive|priciest|expensive)(\s+(one|item|option|deal|product))?$",
        r"^(the\s+)?(highest\s*rated|top\s*rated|best\s*rated|rated\s*wise|rating\s*wise)(\s+(one|item|option|deal|product))?$",
        r"^(the\s+)?(highest\s*quality|best\s*quality|top\s*quality|quality\s*wise|condition\s*wise|brand\s*new)(\s+(one|item|option|deal|product))?$",
        r"\b(the\s+)?(cheaper|cheapest|most\s*expensive|priciest|expensive)\s+(one|item|option|deal|product)\b",
        r"\b(the\s+)?(highest\s*rated|top\s*rated|best\s*rated|rated\s*wise|rating\s*wise)\s*(one|item|option|deal|product)?\b",
        r"\b(the\s+)?(highest\s*quality|best\s*quality|top\s*quality|quality\s*wise|condition\s*wise|brand\s*new)\s*(one|item|option|deal|product)?\b",
        r"\b(?:tell\s+me\s+|know\s+|see\s+|show\s+|give\s+me\s+)?(?:more\s+)?(?:details?|specs?|specifications?|info|information)\s+(?:about|on|of|for)\s+(?:this|that|it|the\s+top\s+deal|the\s+first\s+one|the\s+second\s+one|top\s+deal|this\s+item|this\s+deal)\b",
        r"^(?:more\s+details?(?:\s+on\s+(?:this\s+item|top\s+deal|this|it))?|tell\s+me\s+more(?:\s+details?)?|what\s+are\s+the\s+(?:details?|specs?|specifications?))$",
    ]

    # 2B. Make Offer Patterns
    MAKE_OFFER_PATTERNS = [
        r"\b(make\s+(an\s+)?offer|send\s+(an\s+)?offer|submit\s+(an\s+)?offer)\b",
        r"\b(offer\s+\$?\d+)\b",
        r"\b(give\s+(an\s+)?offer|place\s+(an\s+)?offer)\b",
        r"\b(make\s+offer\s+on\s+phone)\b",
        r"^make\s+(an\s+)?offer$",
        r"^best\s+offer$",
    ]

    # 2C. Modal Dialog Handling Patterns
    DIALOG_PATTERNS = [
        r"\b(click|tap|press|hit)\s+(the\s+)?(ok|okay|continue|proceed|got\s+it|agree|confirm)\b",
        r"\b(click\s+okay\s+and\s+proceed|tap\s+okay\s+and\s+proceed|click\s+ok\s+and\s+proceed|tap\s+ok\s+and\s+proceed)\b",
        r"^(ok|okay|continue|proceed|got\s+it|agree|confirm)$",
        r"\b(click|tap|press|hit)\s+(the\s+)?(cancel|dismiss|no|close)\b",
        r"^(cancel|dismiss|close)$",
    ]

    VARIANT_QUERY_PATTERNS = [
        r"\b(does\s+it\s+come\s+in|comes?\s+in|available\s+in|is\s+there\s+a|do\s+you\s+have|can\s+i\s+get|is\s+it\s+available\s+in)\b",
        r"\b(does\s+(it|this)\s+(have|come\s+in)|has\s+it\s+got)\b",
        r"\b(is\s+([a-zA-Z0-9]+)\s+available)\b",
        r"\b(is\s+there\s+(any\s+)?(black|blue|white|silver|gold|red|green|other\s+color|other\s+size|other\s+variant|warranty))\b",
        r"\b(any\s+(other\s+)?(colors?|sizes?|options?|variants?)\s*(available)?)\b",
    ]

    ORDINAL_MAP = {
        "first": 0, "1st": 0, "1": 0, "top": 0,
        "second": 1, "2nd": 1, "2": 1,
        "third": 2, "3rd": 2, "3": 2,
        "fourth": 3, "4th": 3, "4": 3,
        "fifth": 4, "5th": 4, "5": 4,
        "sixth": 5, "6th": 5, "6": 5,
        "seventh": 6, "7th": 6, "7": 6,
        "eighth": 7, "8th": 7, "8": 7,
        "ninth": 8, "9th": 8, "9": 8,
        "tenth": 9, "10th": 9, "10": 9,
    }

    COLORS = {
        "black", "blue", "white", "silver", "gold", "red", "green", "grey", "gray", 
        "pink", "purple", "yellow", "orange", "brown", "midnight", "starlight", "space gray"
    }

    # 3. Add to Cart
    ADD_TO_CART_PATTERNS = [
        r"\b(add\s+(this|that|it|them|both|\d+|one|two|three|four|five)?\s*to\s*(my\s+)?(shopping\s+)?cart|put\s+(it|this|that|them|both|\d+)?\s+in\s+(the\s+)?(shopping\s+)?cart)\b",
        r"\b(save\s+(this|that|it|them)?\s*to\s*(shopping\s+)?cart)\b",
        r"\b(add\s+to\s+(shopping\s+)?cart)\b",
        r"\b(add\s+(them|both|all)\s+to\s+(my\s+)?(shopping\s+)?cart)\b",
    ]

    # 4. Watchlist (Add to watchlist only; viewing is handled in NAVIGATION_MAP)
    WATCHLIST_PATTERNS = [
        r"\b(add\s+(this|that|it)?\s*to\s*(my\s+)?watch\s*list)\b",
        r"\b(save\s+(this|that|it)?\s*to\s*watch\s*list)\b",
        r"\b(put\s+(this|that|it)?\s*on\s*watch\s*list)\b",
        r"\b(add\s+to\s+watch(\s+this)?(\s+item)?)\b",
        r"\b(add\s+to\s+watch)\b",
    ]

    # 4B. Navigation Destinations (Direct Deep Links into eBay App)
    NAVIGATION_MAP = {
        "watchlist": {
            "patterns": [
                r"\b(view\s+(my\s+)?watchlist|show\s+(me\s+)?(my\s+)?watchlist|open\s+(my\s+)?watchlist|check\s+(my\s+)?watchlist)\b",
                r"^(my\s+)?watchlist$",
            ],
            "url": "https://www.ebay.com/mye/myebay/watchlist",
            "title": "eBay Watchlist",
            "speech": "Opening your eBay Watchlist on your phone screen!",
        },
        "purchases": {
            "patterns": [
                r"\b(view\s+(my\s+)?(purchases|orders|order\s+history|purchase\s+history))\b",
                r"\b(show\s+(me\s+)?(my\s+)?(purchases|orders|order\s+history|purchase\s+history))\b",
                r"\b(open\s+(my\s+)?(purchases|orders|order\s+history))\b",
                r"^(my\s+)?(purchases|orders|order\s+history|purchase\s+history)$",
            ],
            "url": "https://www.ebay.com/mye/myebay/purchasehistory",
            "title": "eBay Purchases & Orders",
            "speech": "Opening your Purchases and Order History on your phone screen!",
        },
        "delivery_tracking": {
            "patterns": [
                r"\b(track\s+(my\s+)?(order|package|item|delivery|shipment))\b",
                r"\b(where\s+is\s+my\s+(order|package|delivery|item|shipment))\b",
                r"\b((order|delivery|package|shipment)\s*(status|tracking))\b",
            ],
            "url": "https://www.ebay.com/mye/myebay/purchasehistory",
            "title": "eBay Order Tracking & Delivery",
            "speech": "Opening your live Order Tracking and Delivery status on your phone screen! You can see your tracking numbers, carrier, and estimated delivery dates right here.",
        },
        "saved": {
            "patterns": [
                r"\b(view\s+(my\s+)?saved(\s+items)?|show\s+(my\s+)?saved(\s+items)?|open\s+(my\s+)?saved(\s+items)?)\b",
                r"^(my\s+)?saved(\s+items)?$",
            ],
            "url": "https://www.ebay.com/mye/myebay/saved",
            "title": "eBay Saved Items",
            "speech": "Opening your Saved Items on your phone screen!",
        },
        "bids_offers": {
            "patterns": [
                r"\b(view\s+(my\s+)?(bids|offers|bids\s*(and|&)\s*offers)|show\s+(my\s+)?(bids|offers|bids\s*(and|&)\s*offers))\b",
                r"^(my\s+)?(bids|offers|bids\s*(and|&)\s*offers)$",
            ],
            "url": "https://www.ebay.com/mye/myebay/bids-offers",
            "title": "eBay Bids & Offers",
            "speech": "Opening your Bids and Offers on your phone screen!",
        },
        "recently_viewed": {
            "patterns": [
                r"\b(view\s+(my\s+)?recently\s+viewed|show\s+(me\s+)?recently\s+viewed|open\s+recently\s+viewed)\b",
                r"^recently\s+viewed$",
            ],
            "url": "https://www.ebay.com/mye/myebay/recentlyviewed",
            "title": "eBay Recently Viewed",
            "speech": "Opening your Recently Viewed items on your phone screen!",
        },
        "selling": {
            "patterns": [
                r"\b(view\s+(my\s+)?selling|show\s+(my\s+)?selling(\s+overview)?|open\s+(my\s+)?selling(\s+overview)?|seller\s+dashboard)\b",
                r"^(my\s+)?selling(\s+overview)?$",
            ],
            "url": "https://www.ebay.com/mys/overview",
            "title": "eBay Selling Overview",
            "speech": "Opening your eBay Selling Dashboard on your phone screen!",
        },
        "messages": {
            "patterns": [
                r"\b(view\s+(my\s+)?messages|show\s+(my\s+)?messages|open\s+(my\s+)?messages|check\s+(my\s+)?messages|inbox)\b",
                r"^(my\s+)?messages$",
            ],
            "url": "https://mesg.ebay.com/mesgweb/ViewMessages/0",
            "title": "eBay Messages",
            "speech": "Opening your eBay Messages on your phone screen!",
        },
    }

    # 5. Quantity Extraction Patterns & Word Map
    WORD_TO_NUMBER = {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
        "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        "a": 1, "an": 1, "single": 1, "couple": 2, "pair": 2
    }

    QUANTITY_PATTERNS = [
        r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s*(?:quantity|qty|items?|pieces?|copies)\b",
        r"\b(?:quantity|qty)\s*(?:of|is|to|=)?\s*(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b",
        r"\b(\d+|one|two|three|four|five)\s+of\s+(?:these|this|them|it)\b",
        r"\bmake\s+it\s+(\d+|one|two|three|four|five)\b",
        r"\bi\s+want\s+(\d+|one|two|three|four|five)\b",
        r"\b(?:add|put|buy)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:to|in|now)\b",
    ]

    # 6. Buy / Checkout (Strictly for active item)
    BUY_CHECKOUT_PATTERNS = [
        r"^(?:i\s*(?:want\s*to|wanna|would\s*like\s*to|'d\s*like\s*to)\s*|want\s*to\s*)?(?:buy|purchase|checkout|place\s+order|order\s+now|buy\s+now)$",
        r"\b((?:i\s*(?:want\s*to|wanna|would\s*like\s*to|'d\s*like\s*to)|want\s*to)\s*(buy|purchase|order|checkout)(?:\s+(this|that|it|this\s+item|these|one|this\s+one|the\s+first\s+one|the\s+second\s+one|now))?)\b",
        r"\b(buy\s+(it|this|that|now|this\s+item|these|one|this\s+one|the\s+first\s+one|the\s+second\s+one|the\s+third\s+one)|purchase\s+(it|this|that|now|this\s+one)|checkout|proceed\s+to\s+checkout)\b",
        r"\b(confirm\s+order|place\s+order|order\s+(it|this|that|now))\b",
        r"\b(proceed\s+to\s+(buy|purchase|checkout)|proceed\s+with\s+(buy|purchase|checkout|order))\b",
        r"\b(buy\s+(it|this|that)?\s*(with|in)?\s*size\s+[0-9]+(?:\.[0-9]+)?)\b",
        r"\b(continue\s+to\s+confirm(\s+order)?|proceed\s+with\s+order|finalize\s+order)\b",
        r"\b(details\s+(entered|added|completed|filled)|i\s+have\s+entered\s+details)\b",
        r"^buy\s+(?:the\s+)?top\s+deal(?:\s+now)?$",
    ]

    # 7. Buying Options Patterns (eBay variation & alternative offers CTA)
    BUYING_OPTIONS_PATTERNS = [
        r"\b(open\s+buying\s+options?|tap\s+buying\s+options?|click\s+buying\s+options?|show\s+buying\s+options?|view\s+buying\s+options?|see\s+buying\s+options?)\b",
        r"\b(buying\s+options?)\b",
        r"\b(okay\s+you\s+tap\s+buying\s+options?|you\s+tap\s+buying\s+options?|tap\s+on\s+buying\s+options?|click\s+on\s+buying\s+options?)\b",
        r"\b(check\s+buying\s+options?|select\s+buying\s+options?|choose\s+buying\s+options?)\b",
        r"\b(what\s+are\s+the\s+buying\s+options?|show\s+options?)\b",
    ]

    # 7B. Filter Adjustment Patterns (Price, format, condition, sort, size, color, location, delivery)
    FILTER_PATTERNS = [
        r"\b(apply\s+(the\s+)?filter|set\s+(the\s+)?filter|add\s+(the\s+)?filter)\b",
        r"\b(filter\s+(by|for|under|below|above|to|with))\b",
        r"\b(price\s+filter|size\s+filter|color\s+filter|condition\s+filter|location\s+filter)\b",
        r"\b(open\s+(the\s+)?filter(\s+screen|\s+menu)?)\b",
        r"\b(sort\s+by\s+(lowest|highest|best|price|newest))\b",
        r"\b(filter\s+under\s*\$?\d+)\b",
        r"\b(filter\s+by\s+(shoe\s+)?size\s+[0-9]+(?:\.[0-9]+)?)\b",
        r"\b(filter\s+by\s+(buy\s+it\s+now|auction|new|used|refurbished|free\s+shipping))\b",
    ]

    # 5. Refinements (specs, colors, price adjustments)
    REFINEMENT_TRIGGERS = [
        r"\bonly show\b",
        r"\bmake it\b",
        r"\bchange (to|it)\b",
        r"\bsort by\b",
        r"\bcheaper\b",
        r"\balso (with|need|want)\b",
        r"\bhow about\b",
        r"\bwhat about\b",
        r"\bswitch to\b",
        r"\bremove (the\s+)?filter\b",
        r"\bin\s+(black|blue|silver|gold|grey|white|red|green|midnight|starlight|pink|purple|yellow)\b",
        r"\b(128|256|512)\s*gb\b",
        r"\b1\s*tb\b",
        r"\b(8|16|32|64)\s*gb\s*ram\b",
        r"\bunder\s*\$?\d+\b",
        r"\bbelow\s*\$?\d+\b",
        r"\bshow\s+more\b",
        r"\breasonable\b",
        r"\bcheapest\b",
        r"\bcheap\b",
        r"\bhigher rate\b",
        r"\bhigh rate\b",
        r"\bhigh price\b",
        r"\bhighest price\b",
        r"\bexpensive\b",
        r"\bpremium\b",
        r"\bexclude\b",
        r"\bmodels?\s+with\b",
        r"\b(intel|amd|core|ryzen|processor|cpu|gpu)\b",
        r"\b(i[3579]|m[1-4])\b",
        r"\bwithout\b",
        r"\bwith\s+an?\b",
        r"\bfilter\s+by\b",
        r"\bbrand\s+new\b",
        r"\bnew\s+only\b",
    ]

    EXPLAIN_MATCHES_PATTERNS = [
        r"\b(?:show|give|tell|list)\s+(?:me\s+)?(?:the\s+)?(?:\d+|three|two|four|five|top|best)?\s*(?:best\s+)?matches\s+and\s+explain\b",
        r"\bexplain\s+(?:which|why|how)\s+(?:requirement\s+)?(?:each|these|they|the\s+matches)\s+(?:makes?\s+each\s+one\s+)?qualify\b",
        r"\b(?:explain|tell\s+me)\s+(?:why|how)\s+(?:these|they|each)\s+(?:qualify|match|fit)\b",
        r"\bcompare\s+(?:the\s+)?(?:\d+|three|top|best)\s+(?:matches|options|deals|items)\b",
        r"\bwhich\s+(?:one|requirement)\s+(?:is\s+best|makes\s+each\s+one\s+qualify)\b",
        r"\bwhy\s+does\s+each\s+one\s+qualify\b",
        r"\bshow\s+(?:me\s+)?(?:the\s+)?(?:\d+|three|top)\s+best\s+matches\b",
        r"\bexplain\s+each\s+(?:match|item|option|one)\b",
    ]

    @classmethod
    def is_explain_matches_intent(cls, prompt: str) -> bool:
        p = prompt.lower().strip()
        return any(bool(re.search(pat, p)) for pat in cls.EXPLAIN_MATCHES_PATTERNS)

    CLEAR_FILTERS_PATTERNS = [
        r"\b(?:clear|reset|remove)\s+(?:all\s+)?filters?\b",
        r"\b(?:reset|start\s+over)\s+search\b",
        r"\bclear\s+all\b",
    ]

    REMOVE_FILTER_PATTERNS = [
        r"\b(?:remove|delete|drop|clear|no)\s+(?:the\s+)?(?:price|budget|brand|condition|color|size|ram|storage)\s+(?:filter|limit|constraint)?\b",
        r"\b(?:without|no)\s+(?:price|budget)\s*(?:limit|cap)?\b",
        r"\bany\s+(?:price|condition|brand|color)\b",
    ]

    @classmethod
    def is_clear_filters_intent(cls, prompt: str) -> bool:
        p = prompt.lower().strip()
        return any(bool(re.search(pat, p)) for pat in cls.CLEAR_FILTERS_PATTERNS)

    @classmethod
    def is_remove_filter_intent(cls, prompt: str) -> bool:
        p = prompt.lower().strip()
        return any(bool(re.search(pat, p)) for pat in cls.REMOVE_FILTER_PATTERNS)

    @classmethod
    def extract_field_to_remove(cls, prompt: str) -> Optional[str]:
        p = prompt.lower().strip()
        if re.search(r"\b(?:price|budget|cost)\b", p):
            return "price"
        if re.search(r"\b(?:brand|maker)\b", p):
            return "brand"
        if re.search(r"\b(?:condition)\b", p):
            return "conditions"
        if re.search(r"\b(?:color|colour)\b", p):
            return "color"
        if re.search(r"\b(?:size|shoe size)\b", p):
            return "size"
        if re.search(r"\b(?:ram|memory)\b", p):
            return "ram"
        if re.search(r"\b(?:storage|ssd|hard drive)\b", p):
            return "storage"
        return None

    @classmethod
    def remove_constraint(cls, active_state: Dict[str, Any], field: str) -> Dict[str, Any]:
        """Removes a specific constraint from active state (Phase 3: REMOVE operation)."""
        from backend.conversation.patches import remove_field
        return remove_field(active_state, field)

    @classmethod
    def clear_filters(cls, active_state: Dict[str, Any]) -> Dict[str, Any]:
        """Clears all filter constraints while keeping primary search query (Phase 3: CLEAR operation)."""
        from backend.conversation.patches import clear_filters
        return clear_filters(active_state)

    KNOWN_ENTITIES = []

    @classmethod
    def extract_target_index(cls, prompt: str) -> Optional[int]:
        """Extracts 0-based candidate item index from prompt if user references an ordinal or number."""
        clean = re.sub(r"[^\w\s#]", " ", prompt.lower()).strip()
        if re.search(r"\b(?:cheapest|lowest|newest|highest|price|soonest|ending)\s+first\b", clean):
            clean = re.sub(r"\b(?:cheapest|lowest|newest|highest|price|soonest|ending)\s+first\b", " ", clean)
        words = clean.split()

        # Ignore if this is a consultative explain matches request
        if cls.is_explain_matches_intent(prompt):
            return None

        # Ignore if this is clearly a quantity specification (e.g. "quantity 3", "3 quantity", "3 items")
        if re.search(r"\b(?:quantity|qty)\b", clean) or re.search(r"\b\d+\s*(?:quantity|qty|pieces?|items?)\b", clean):
            return None

        # Check 'Option A', 'Option B', 'Option C', 'Select A', 'Select B', 'Select C'
        m_letter = re.search(r"\b(?:(?:item|option|choice|select|choose|pick|like)\s+(?:option\s+)?|^)([a-e])\b", clean)
        if m_letter and re.search(r"\b(?:option|choice|select|choose|pick|compare|between|like)\b", clean):
            letter = m_letter.group(1).lower()
            if not (letter == "a" and re.search(r"\b(?:select|choose|pick|like)\s+a\s+\w+", clean)):
                return ord(letter) - ord("a")

        # Check 'item N', 'option N', 'deal N', 'number N', '#N'
        m_num = re.search(r"\b(?:item|option|number|deal|choice|#)\s*(\d{1,2})\b", clean)
        if m_num:
            idx = int(m_num.group(1)) - 1
            if 0 <= idx < 100:
                return idx

        # Check explicit ordinals like '1st', '2nd', '3rd', '4th', '21st'
        m_ord = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b", clean)
        if m_ord:
            idx = int(m_ord.group(1)) - 1
            if 0 <= idx < 100:
                return idx

        # Check word mappings: 'first', 'second', 'third', '2nd', etc.
        for word in words:
            if word in cls.ORDINAL_MAP:
                if word.isdigit():
                    # Standalone digit command (e.g. "2", "open 2")
                    if len(words) <= 2:
                        return cls.ORDINAL_MAP[word]
                    # Preceded by explicit selection verb (e.g. "open 2", "select 1")
                    if re.search(r"\b(?:open|select|choose|pick|show|take)\s+(?:the\s+)?(?:" + word + r")\b", clean):
                        return cls.ORDINAL_MAP[word]
                elif word in {"one", "two", "three", "four", "five"}:
                    # Cardinal words (e.g. "open one", "select two", "item two")
                    if len(words) <= 2:
                        return cls.ORDINAL_MAP[word]
                    if re.search(r"\b(?:open|select|choose|pick|show|take|item|option|deal)\s+(?:the\s+)?(?:" + word + r")\b", clean):
                        return cls.ORDINAL_MAP[word]
                else:
                    # True ordinals: first, second, third, 1st, 2nd, etc.
                    return cls.ORDINAL_MAP[word]

        return None

    @classmethod
    def is_view_cart_intent(cls, prompt: str) -> bool:
        p = prompt.lower().strip()
        return any(bool(re.search(pat, p)) for pat in cls.VIEW_CART_PATTERNS)

    @classmethod
    def is_select_and_open_intent(cls, prompt: str, active_state: Optional[Dict[str, Any]] = None) -> bool:
        p = prompt.lower().strip()
        if (cls.is_add_to_cart_intent(prompt) or 
            cls.is_buy_checkout_intent(prompt) or 
            cls.is_view_cart_intent(prompt) or 
            cls.is_make_offer_intent(prompt) or 
            cls.is_dialog_action_intent(prompt) or
            cls.is_explain_matches_intent(prompt)):
            return False

        # Guard: If prompt begins with search starter (Find / Search / Look for / Show me / Get me),
        # it is a search intent across all candidates or a compound search, unless it matches an item selection pattern!
        if re.search(r"^(?:find|search(?:\s+for)?|look\s+for|show(?:\s+me)?|get(?:\s+me)?)\b", p):
            if not any(bool(re.search(pat, p)) for pat in cls.SELECT_OPEN_PATTERNS) and cls.extract_target_index(p) is None:
                return False

        # Guard 2: If active state has NO candidate items yet, any command mentioning a product noun or resolving a category is a SEARCH, never an item selection!
        if not (active_state and active_state.get("items")):
            try:
                from backend.ebay.category_resolver import CategoryResolver
                c_id, _, _ = CategoryResolver.resolve_category_sync(p)
                if c_id:
                    return False
            except Exception:
                pass
            has_product = cls.contains_product_noun(p)
            if has_product:
                return False

        clean_p = re.sub(r"[^\w\s#$]", " ", p).strip()

        # 1. Any ordinal or number reference ('first one', '2nd one', 'second', '2nd', 'open 2', etc.)
        if cls.extract_target_index(clean_p) is not None:
            return True

        # 2. Match standard selection regex patterns (e.g. 'open the cheaper one', 'the Garmin one', etc.)
        if any(bool(re.search(pat, clean_p)) for pat in cls.SELECT_OPEN_PATTERNS):
            return True

        # 3. If user is asking for a filter or refinement (e.g. 'only show', 'make it 32GB', 'under $500', 'show cheaper')
        # and did not match selection patterns, it belongs to search refinement
        if any(bool(re.search(trig, p)) for trig in cls.REFINEMENT_TRIGGERS):
            return False

        # 3. Check against candidate items (supports partial/half titles like 'The Pavilion one', '840 G7', 'EliteBook')
        if active_state and (active_state.get("items") or active_state.get("screen_items")):
            res = UnifiedContextResolver.resolve(clean_p, active_state)
            if res.get("status") == "resolved" and res.get("match_type") not in ("active_item_checkout", "top_candidate_checkout"):
                return True

        # 3B. If active_state has candidates, match against item titles or prices
        if active_state and active_state.get("items"):
            items = active_state.get("items", [])

            # Check price match (e.g. '$489', '489.00')
            prices = re.findall(r"\$?(\d{2,5}(?:\.\d{2})?)", clean_p)
            for pr in prices:
                try:
                    pv = float(pr)
                    for it in items:
                        ipv = float(it.get("price", {}).get("value", -1))
                        if abs(ipv - pv) < 1.0:
                            return True
                except Exception:
                    pass

            # Check if prompt includes an explicit selection verb (open/select/take/choose/pick) and matches candidate keywords
            is_open_prefix = bool(re.search(r"\b(open|view|select|take|choose|pick)\b", clean_p))
            words = [w for w in re.findall(r"\b[a-zA-Z0-9]+\b", clean_p) if w not in {
                "open", "show", "view", "select", "take", "choose", "pick", "the", "that", 
                "this", "one", "deal", "item", "product", "option", "me", "please"
            }]
            if words and is_open_prefix:
                for it in items:
                    title_lower = it.get("title", "").lower()
                    matches = sum(1 for w in words if w in title_lower)
                    if len(words) >= 2 and matches >= len(words) * 0.5:
                        return True
                    if matches >= 1 and len(words) == 1:
                        return True

        return False

    COMMON_PRODUCT_NOUNS = []

    @classmethod
    def contains_product_noun(cls, prompt: str) -> bool:
        """Universally checks whether a prompt contains a product noun using dynamic category resolution."""
        p = (prompt or "").lower().strip()
        try:
            from backend.ebay.category_resolver import CategoryResolver
            c_id, c_name, status = CategoryResolver.resolve_category_sync(p)
            if c_id and c_name and str(status or "").lower() not in {"ambiguous", "unresolved", "none"}:
                return True
        except Exception:
            pass
        return False

    SEARCH_STARTERS = [
        r"\b(search\s*(?:for)?|find\s*(?:me)?|look\s*for|looking\s*for|show(?:\s*me)?|get(?:\s*me)?)\b",
        r"\b(i\s*want\s*to\s*buy|i\s*need\s*to\s*buy|i\s*want\s*(a|an|some))\b",
    ]

    @classmethod
    def is_navigation_intent(cls, prompt: str) -> bool:
        """Checks if user prompt is requesting to open a specific eBay portal section (Watchlist, Purchases, Messages, etc.)."""
        p = prompt.lower().strip()
        for dest, info in cls.NAVIGATION_MAP.items():
            if any(bool(re.search(pat, p)) for pat in info["patterns"]):
                return True
        return False

    @classmethod
    def get_navigation_destination(cls, prompt: str) -> Optional[Dict[str, str]]:
        """Returns metadata for requested navigation destination (url, title, speech)."""
        p = prompt.lower().strip()
        for dest, info in cls.NAVIGATION_MAP.items():
            if any(bool(re.search(pat, p)) for pat in info["patterns"]):
                return info
        return None

    @classmethod
    def is_watchlist_intent(cls, prompt: str) -> bool:
        """Detects if user wants to ADD the current product to their eBay Watchlist."""
        p = prompt.lower().strip()
        # If user wants to VIEW/OPEN the watchlist, route to navigation instead
        if any(w in p for w in ["open", "view", "show"]):
            return False
        return any(bool(re.search(pat, p)) for pat in cls.WATCHLIST_PATTERNS)

    @classmethod
    def is_buying_options_intent(cls, prompt: str) -> bool:
        """Detects if user is asking to open or tap 'Buying options' on the active eBay listing."""
        p = prompt.lower().strip()
        if any(w in p for w in ["search for", "find me", "look for"]):
            return False
        return any(bool(re.search(pat, p)) for pat in cls.BUYING_OPTIONS_PATTERNS)

    @classmethod
    def is_filter_intent(cls, prompt: str) -> bool:
        """Detects if user is asking to open or adjust filters on the current search results screen."""
        p = prompt.lower().strip()
        if any(w in p for w in ["search for", "find me", "look for"]):
            return False
        return any(bool(re.search(pat, p)) for pat in cls.FILTER_PATTERNS)

    @classmethod
    def is_make_offer_intent(cls, prompt: str) -> bool:
        """Detects if user is asking to make an offer on the active listing."""
        p = prompt.lower().strip()
        return any(bool(re.search(pat, p)) for pat in cls.MAKE_OFFER_PATTERNS)

    @classmethod
    def extract_offer_amount(cls, prompt: str) -> Optional[str]:
        """Extracts offer amount (e.g. '$300', '300') if present in prompt."""
        p = prompt.lower().strip()
        m = re.search(r"\$?\s*(\d+(?:\.\d{2})?)", p)
        if m and any(w in p for w in ["offer", "give", "submit", "send"]):
            return m.group(1)
        return None

    @classmethod
    def is_dialog_action_intent(cls, prompt: str) -> bool:
        """Detects if user is responding to or requesting to handle an active modal dialog (OK/Cancel)."""
        p = prompt.lower().strip()
        return any(bool(re.search(pat, p)) for pat in cls.DIALOG_PATTERNS)

    @classmethod
    def extract_dialog_action(cls, prompt: str) -> str:
        """Extracts 'ok' or 'cancel' action from prompt."""
        p = prompt.lower().strip()
        if any(w in p for w in ["cancel", "dismiss", "no", "close"]):
            return "cancel"
        return "ok"

    @classmethod
    def extract_quantity(cls, prompt: str) -> Optional[int]:
        """Extracts desired purchase/selection quantity (1-99) from prompt."""
        p = prompt.lower().strip()
        for pat in cls.QUANTITY_PATTERNS:
            m = re.search(pat, p)
            if m:
                val_str = m.group(1).lower()
                if val_str.isdigit():
                    qty = int(val_str)
                    if 1 <= qty <= 99:
                        return qty
                elif val_str in cls.WORD_TO_NUMBER:
                    return cls.WORD_TO_NUMBER[val_str]
        return None

    @classmethod
    def extract_variant(cls, prompt: str, active_state: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, str]]:
        """Extracts variant type and value (e.g. Size='10', Color='Black', Volume='3.4 oz') from user prompt."""
        from backend.actions.variant_manager import VariantManager
        p = prompt.lower().strip()
        state = active_state or {}

        # 0. Chip pattern: e.g. "Size: 10", "Color: Black", "Volume: 3.4 oz"
        m_chip = re.match(r"^([a-zA-Z0-9_\s]+)\s*:\s*(.+)$", prompt.strip())
        if m_chip:
            c_aspect = m_chip.group(1).strip()
            c_val = m_chip.group(2).strip()
            canon = VariantManager.canonicalize_aspect_name(c_aspect)
            req_vars = [VariantManager.canonicalize_aspect_name(v) for v in (state.get("required_variants") or [])]
            pending_opts = state.get("pending_variant_options") or {}
            if canon in VariantManager.VARIANT_ASPECT_NAMES or canon in req_vars or c_aspect in pending_opts or canon in pending_opts:
                return {"type": canon, "value": c_val}

        # 1. Size extraction (e.g. 'size 10', 'shoe size 9.5', 'size 11', 'us 10', 'Size: 10')
        m_size = re.search(r"\b(?:shoe\s+)?size(?:\s*:|:)?\s+([0-9]+(?:\.[0-9]+)?|[smlxSMLX]+)\b", p)
        if m_size:
            return {"type": "Size", "value": m_size.group(1)}
        m_size2 = re.search(r"\b([0-9]+(?:\.[0-9]+)?)\s*(?:size|shoe\s+size|us\s+size)\b", p)
        if m_size2:
            return {"type": "Size", "value": m_size2.group(1)}
        m_size3 = re.search(r"\bus\s+([0-9]+(?:\.[0-9]+)?)\b", p)
        if m_size3:
            return {"type": "Size", "value": m_size3.group(1)}

        # 1B. Standalone size or option token when answering a pending variant question
        req_vars = [VariantManager.canonicalize_aspect_name(v) for v in (state.get("required_variants") or [])]
        pending_opts = state.get("pending_variant_options") or {}
        is_pending_cart = bool(state.get("pending_cart_action"))

        if is_pending_cart or req_vars or pending_opts:
            # Check if prompt directly matches an option in pending_variant_options
            for asp, opts in pending_opts.items():
                canon_asp = VariantManager.canonicalize_aspect_name(asp)
                for opt in opts:
                    if str(opt).strip().lower() == p or (len(p) >= 2 and p in str(opt).strip().lower()):
                        return {"type": canon_asp, "value": str(opt).strip()}

            # If size is required, check pure numeric/letter size token
            if any("size" in str(v).lower() for v in req_vars) or any("size" in str(k).lower() for k in pending_opts):
                m_standalone = re.match(r"^(?:size\s+)?([0-9]+(?:\.[0-9]+)?|[smlxSMLX]+)$", p)
                if m_standalone:
                    return {"type": "Size", "value": m_standalone.group(1)}

        # 2. Color extraction (e.g. 'color black', 'black color', 'in blue color', 'black')
        for col in cls.COLORS:
            if re.search(r"\b" + re.escape(col) + r"\b", p):
                if not bool(re.search(r"\b" + re.escape(col) + r"\s+[a-zA-Z]{3,}\b", p)):
                    return {"type": "Color", "value": col.capitalize()}
        m_col2 = re.search(r"\b([a-zA-Z]+)\s+(?:color|colour)\b", p)
        if m_col2 and m_col2.group(1) not in {"what", "which", "the", "any", "this", "that", "it", "and", "with"}:
            return {"type": "Color", "value": m_col2.group(1).capitalize()}
        m_col = re.search(r"\b(?:color|colour)\s+(?:is|to|in|=)?\s*([a-zA-Z]+)\b", p)
        if m_col and m_col.group(1) not in {"is", "the", "a", "an", "this", "that", "it", "any", "and", "with", "or", "size", "quantity"}:
            return {"type": "Color", "value": m_col.group(1).capitalize()}

        # 3. Volume extraction (e.g. '3.4 oz', '100ml', '3.4 fl oz', 'Volume: 100ml')
        m_vol = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:fl\s*oz|fluid\s*ounces?|oz|ml)\b", p)
        if m_vol:
            return {"type": "Volume", "value": m_vol.group(0).strip()}

        # 4. Weight extraction (e.g. '2 lbs', '500g', '1 kg', '16 oz')
        m_wt = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:lbs?|pounds?|kg|kilograms?|grams?)\b", p)
        if m_wt and not m_vol:
            return {"type": "Weight", "value": m_wt.group(0).strip()}

        # 5. Pack / Count extraction (e.g. 'pack of 2', '2 pack', '24 count')
        m_pk = re.search(r"\b(?:pack\s+of\s+(\d+)|(\d+)\s*(?:pack|count|pk)|count\s+of\s+(\d+))\b", p)
        if m_pk:
            val = m_pk.group(1) or m_pk.group(2) or m_pk.group(3)
            return {"type": "Pack Size", "value": f"{val} Pack"}

        # 6. RAM / Memory extraction (e.g. '16 GB RAM', 'choose 16 gb ram', '32gb ram')
        m_ram = re.search(r"\b(\d+)\s*(?:gb|g)\s*(?:ram|memory)\b", p)
        if m_ram:
            return {"type": "RAM", "value": f"{m_ram.group(1)} GB"}
        m_ram2 = re.search(r"\b(?:ram|memory)\s*(?:to|is|=)?\s*(\d+)\s*(?:gb|g)?\b", p)
        if m_ram2:
            return {"type": "RAM", "value": f"{m_ram2.group(1)} GB"}

        # 7. Storage / SSD extraction (e.g. '512 GB SSD', '256 gb storage', '1 tb ssd')
        m_ssd = re.search(r"\b(\d+)\s*(?:gb|tb)\s*(?:ssd|storage|hdd|drive)\b", p)
        if m_ssd:
            return {"type": "Storage", "value": m_ssd.group(0).upper()}

        return None

    @classmethod
    def extract_all_variants(cls, prompt: str, active_state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Extracts ALL variant attributes and quantity specified in prompt.
        Returns a dictionary e.g.:
          {"Size": "10", "Color": "Black", "Quantity": 2}
        """
        from backend.actions.variant_manager import VariantManager
        p = prompt.lower().strip()
        state = active_state or {}
        variants: Dict[str, Any] = {}

        # 0. Chip pattern: e.g. "Size: 10", "Color: Black", "Volume: 3.4 oz"
        m_chip = re.match(r"^([a-zA-Z0-9_\s]+)\s*:\s*(.+)$", prompt.strip())
        if m_chip:
            c_aspect = m_chip.group(1).strip()
            c_val = m_chip.group(2).strip()
            canon = VariantManager.canonicalize_aspect_name(c_aspect)
            req_vars = [VariantManager.canonicalize_aspect_name(v) for v in (state.get("required_variants") or [])]
            pending_opts = state.get("pending_variant_options") or {}
            if canon in VariantManager.VARIANT_ASPECT_NAMES or canon in req_vars or c_aspect in pending_opts or canon in pending_opts:
                variants[canon] = c_val

        # 1. Size extraction (e.g. 'size 10', 'shoe size 9.5', 'us 10', 'size 10.5', '10 size', 'Size: 10')
        m_size = re.search(r"\b(?:shoe\s+)?size(?:\s*:|:)?\s+([0-9]+(?:\.[0-9]+)?|[smlxSMLX]+)\b", p)
        if m_size:
            variants["Size"] = m_size.group(1)
        else:
            m_size2 = re.search(r"\b([0-9]+(?:\.[0-9]+)?)\s*(?:size|shoe\s+size|us\s+size)\b", p)
            if m_size2:
                variants["Size"] = m_size2.group(1)
            else:
                m_size3 = re.search(r"\bus\s+([0-9]+(?:\.[0-9]+)?)\b", p)
                if m_size3:
                    variants["Size"] = m_size3.group(1)

        # 1B. Standalone size or option token when answering a pending variant question
        req_vars = [VariantManager.canonicalize_aspect_name(v) for v in (state.get("required_variants") or [])]
        pending_opts = state.get("pending_variant_options") or {}
        is_pending_cart = bool(state.get("pending_cart_action"))

        if is_pending_cart or req_vars or pending_opts:
            for asp, opts in pending_opts.items():
                canon_asp = VariantManager.canonicalize_aspect_name(asp)
                for opt in opts:
                    if str(opt).strip().lower() == p or (len(p) >= 2 and p in str(opt).strip().lower()):
                        variants[canon_asp] = str(opt).strip()

            if "Size" not in variants:
                if any("size" in str(v).lower() for v in req_vars) or any("size" in str(k).lower() for k in pending_opts):
                    m_standalone = re.match(r"^(?:size\s+)?([0-9]+(?:\.[0-9]+)?|[smlxSMLX]+)$", p)
                    if m_standalone:
                        variants["Size"] = m_standalone.group(1)

        # 2. Color extraction (e.g. 'black', 'black color', 'color black', 'in blue')
        for col in cls.COLORS:
            if re.search(r"\b" + re.escape(col) + r"\b", p):
                if not bool(re.search(r"\b" + re.escape(col) + r"\s+[a-zA-Z]{3,}\b", p)):
                    variants["Color"] = col.capitalize()
                    break
        if "Color" not in variants:
            m_col2 = re.search(r"\b([a-zA-Z]+)\s+(?:color|colour)\b", p)
            if m_col2 and m_col2.group(1) not in {"what", "which", "the", "any", "this", "that", "it", "and", "with"}:
                variants["Color"] = m_col2.group(1).capitalize()
            else:
                m_col = re.search(r"\b(?:color|colour)\s+(?:is|to|in|=)?\s*([a-zA-Z]+)\b", p)
                if m_col and m_col.group(1) not in {"is", "the", "a", "an", "this", "that", "it", "any", "and", "with", "or", "size", "quantity"}:
                    variants["Color"] = m_col.group(1).capitalize()

        # 3. Volume extraction
        m_vol = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:fl\s*oz|fluid\s*ounces?|oz|ml)\b", p)
        if m_vol:
            variants["Volume"] = m_vol.group(0).strip()

        # 4. Weight extraction
        m_wt = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:lbs?|pounds?|kg|kilograms?|grams?)\b", p)
        if m_wt and not m_vol:
            variants["Weight"] = m_wt.group(0).strip()

        # 5. Pack / Count extraction
        m_pk = re.search(r"\b(?:pack\s+of\s+(\d+)|(\d+)\s*(?:pack|count|pk)|count\s+of\s+(\d+))\b", p)
        if m_pk:
            val = m_pk.group(1) or m_pk.group(2) or m_pk.group(3)
            variants["Pack Size"] = f"{val} Pack"

        # 6. RAM / Memory extraction
        m_ram = re.search(r"\b(\d+)\s*(?:gb|g)\s*(?:ram|memory)\b", p)
        if m_ram:
            variants["RAM"] = f"{m_ram.group(1)} GB"
        else:
            m_ram2 = re.search(r"\b(?:ram|memory)\s*(?:to|is|=)?\s*(\d+)\s*(?:gb|g)?\b", p)
            if m_ram2:
                variants["RAM"] = f"{m_ram2.group(1)} GB"

        # 7. Storage / SSD extraction (must include ssd/storage/hdd/drive keyword)
        m_ssd = re.search(r"\b(\d+)\s*(gb|tb)\s*(ssd|storage|hdd|drive)\b", p)
        if m_ssd:
            num = m_ssd.group(1)
            unit = m_ssd.group(2).upper()
            typ = m_ssd.group(3).upper()
            variants["Storage"] = f"{num} {unit} {typ}"

        # 8. Quantity extraction
        qty = cls.extract_quantity(p)
        if qty is not None:
            variants["Quantity"] = qty

        return variants

    @classmethod
    def extract_queried_option(cls, prompt: str) -> Optional[Dict[str, str]]:
        """Extracts which variant attribute the user is asking about (e.g. 'Does it come in black?' -> Color=Black)."""
        p = prompt.lower().strip()
        # 1. Colors
        for col in cls.COLORS:
            if re.search(r"\b" + re.escape(col) + r"\b", p):
                return {"type": "Color", "value": col.capitalize()}
        # 2. RAM
        m_ram = re.search(r"\b(\d+)\s*(?:gb|g)\s*(?:ram|memory)?\b", p)
        if m_ram and "ram" in p:
            return {"type": "RAM", "value": f"{m_ram.group(1)} GB"}
        # 3. Storage
        m_ssd = re.search(r"\b(\d+)\s*(?:gb|tb)\s*(?:ssd|storage|hdd|drive)?\b", p)
        if m_ssd and any(w in p for w in ["ssd", "storage", "drive", "disk", "tb"]):
            return {"type": "Storage", "value": m_ssd.group(0).upper()}
        # 4. Size
        m_sz = re.search(r"\bsize\s+([0-9]+(?:\.[0-9]+)?|[smlxSMLX]+)\b", p)
        if m_sz:
            return {"type": "Size", "value": m_sz.group(1)}
        return None

    @classmethod
    def is_variant_intent(cls, prompt: str) -> bool:
        """Checks if user prompt is requesting a variant selection (size, color, etc.) on the ACTIVE item."""
        p = prompt.lower().strip()
        if cls.is_variant_query_intent(prompt):
            return False
        # If user explicitly uses an open/show verb to choose an item (e.g. 'open the black one', 'show the black one'),
        # it is an item selection from search results, NOT a variant adjustment on the current item!
        if re.search(r"\b(open|show\s+me|view)\b", p):
            return False
        # If the prompt contains product nouns (e.g. 'shoes', 'laptop', 'nike') or price triggers ('under $90'), it is a SEARCH, never a variant adjustment!
        has_product = cls.contains_product_noun(p)
        if has_product and any(k in p for k in ["under", "below", "with", "in", "for", "$", "dollar", "refurbished", "new", "used"]):
            return False
        if len(p.split()) > 5 and has_product:
            return False
        return cls.extract_variant(prompt) is not None

    @classmethod
    def is_quantity_intent(cls, prompt: str, active_state: Optional[Dict[str, Any]] = None) -> bool:
        """Checks if user is updating quantity for the current item."""
        p = prompt.lower().strip()
        if cls.extract_target_index(prompt) is not None:
            return False
        has_product = cls.contains_product_noun(p)
        if has_product and any(k in p for k in ["under", "below", "with", "in", "for", "$", "dollar"]):
            return False
        return cls.extract_quantity(prompt) is not None

    @classmethod
    def is_variant_query_intent(cls, prompt: str) -> bool:
        """Detects if user is asking about variant availability (e.g. 'Does it come in black?')."""
        p = prompt.lower().strip()
        return any(bool(re.search(pat, p)) for pat in cls.VARIANT_QUERY_PATTERNS)

    @classmethod
    def is_new_search_query(cls, prompt, active_state=None):
        """Compatibility query; never independently overrides the turn decision."""
        from backend.conversation.interpreter import interpret_local
        from backend.conversation.policy import TurnPolicy
        from backend.domain.contracts import RequestContext, Operation
        state = active_state or {}
        decision = TurnPolicy.decide(prompt, interpret_local(prompt, state), RequestContext(), state)
        return decision.operation == Operation.NEW_SEARCH

    @classmethod
    def is_add_to_cart_intent(cls, prompt: str) -> bool:
        p = prompt.lower().strip()
        if cls.is_view_cart_intent(prompt) or cls.is_watchlist_intent(prompt):
            return False
        return any(bool(re.search(pat, p)) for pat in cls.ADD_TO_CART_PATTERNS)

    @classmethod
    def is_buy_checkout_intent(cls, prompt: str, active_state: Optional[Dict[str, Any]] = None) -> bool:
        p = prompt.lower().strip()
        if cls.is_add_to_cart_intent(prompt) or cls.is_view_cart_intent(prompt) or cls.is_watchlist_intent(prompt) or cls.is_navigation_intent(prompt):
            return False

        # If user starts with shopping verbs followed by indefinite articles (e.g. "buy a...", "want to buy an..."),
        # it is ALWAYS a search / new product discovery, NEVER checkout!
        if re.search(r"\b(i\s*want\s*to\s*buy|i\s*need\s*to\s*buy|i\s*want|buy|purchase|order|get)\s+(a|an|some)\b", p):
            return False

        # Guard 1: If prompt begins with search starter (Find / Search / Look for / Show me / Get me / Browse / List),
        # it is a search/discovery intent across items, NEVER a checkout on an active item!
        if re.search(r"^(?:find|search(?:\s+for)?|look\s+for|looking\s+for|show(?:\s+me)?|get(?:\s+me)?|browse|list)\b", p):
            return False

        # Guard 2: If prompt mentions buying formats in a search/filter specification context
        # (e.g. "available through auction or Buy It Now", "with Buy It Now", "either auction or Buy It Now")
        if re.search(r"\b(?:available\s+(?:through|via|in|with)|through|either|or)\s+(?:auction|buy\s+it\s+now|fixed\s+price|best\s+offer)\b", p):
            return False
        if re.search(r"\b(?:auction\s+or\s+buy\s+it\s+now|buy\s+it\s+now\s+or\s+auction)\b", p):
            return False

        # Check if it matches buy checkout patterns
        matches_buy = any(bool(re.search(pat, p)) for pat in cls.BUY_CHECKOUT_PATTERNS)
        if not matches_buy:
            return False

        # If there are descriptive/product words after buy/purchase/order that are NOT checkout action keywords,
        # it is a product search, NOT a checkout! E.g. "buy infinix hot 9 play", "buy sony headphones"
        m_after = re.search(r"\b(?:buy|purchase|order)\s+(.+)$", p)
        if m_after:
            tail = m_after.group(1).strip()
            action_tokens = {
                "it", "this", "that", "these", "this item", "item", "now", "here",
                "one", "this one", "the first one", "the second one", "the third one",
                "first", "second", "third",
                "please", "directly"
            }
            is_size_spec = bool(re.search(r"^(?:with\s+|in\s+)?size\s+[0-9]+(?:\.[0-9]+)?$", tail))
            is_qty_spec = bool(re.search(r"^(?:now\s+)?(?:with\s+)?(?:quantity|qty)?\s*(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)?(?:\s+now)?$", tail))
            if tail not in action_tokens and not all(t in action_tokens for t in tail.split()) and not is_size_spec and not is_qty_spec:
                return False

        # If user explicitly introduces a new product noun (e.g. "buy an iphone", "cameras available Buy It Now"), it is a search, NOT checkout!
        has_new_product = cls.contains_product_noun(p)
        if has_new_product and any(k in p for k in ["a", "an", "some", "new", "used", "under", "for", "with", "through", "available", "or", "auction", "find", "search", "options"]):
            return False

        return True

    @classmethod
    def find_target_item(cls, prompt: str, active_state: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Resolves which item from the candidate list or screen the user is referring to via UnifiedContextResolver."""
        if not active_state:
            return None
        res = UnifiedContextResolver.resolve(prompt, active_state)
        if res.get("status") == "resolved":
            return res.get("item")
        # On ambiguous or unresolved status, do NOT guess candidates[0]
        return None

    @classmethod
    def resolve_conversational_slot_reply(cls, prompt: str, active_state: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Checks if the user is replying to a conversational option prompt or clicking a suggested chip:
        - 'Condition: Open box (from $219)' or 'Open box' or 'Excellent - Refurbished'
        - '<Aspect Name>: <Value>' (e.g. 'Screen Size: 15.6 in', 'Maximum Resolution: 2560 x 1440')
        - Matching an offered option in active_state['pending_slot'] or active_state['unexplored_aspects']
        - 'Show lowest priced options' / 'Show cheaper options'
        """
        if not active_state or not active_state.get("search_query"):
            return None
        p_raw = prompt.strip()
        p_low = p_raw.lower()

        # 1. Explicit 'Condition: <val>' chip or standalone condition phrase
        m_cond_chip = re.match(r"^condition\s*:\s*([^(]+?)(?:\s*\(.*\))?$", p_raw, flags=re.I)
        if m_cond_chip:
            c_val = m_cond_chip.group(1).strip()
            return {"type": "condition", "value": c_val}

        STANDALONE_CONDITIONS = {
            "open box": "Open Box",
            "excellent refurbished": "Excellent - Refurbished",
            "excellent - refurbished": "Excellent - Refurbished",
            "very good refurbished": "Very Good - Refurbished",
            "very good - refurbished": "Very Good - Refurbished",
            "good refurbished": "Good - Refurbished",
            "good - refurbished": "Good - Refurbished",
            "certified refurbished": "Certified - Refurbished",
            "certified - refurbished": "Certified - Refurbished",
            "brand new": "New",
            "new": "New",
            "used": "Used",
            "pre-owned": "Used",
        }
        p_clean_cond = re.sub(r"^(?:go\s+with|select|choose|pick|apply|show\s+me|make\s+it|i\s+want)\s+", "", p_low).strip()
        p_clean_cond = re.sub(r"\s+(?:condition|ones?|options?|please)$", "", p_clean_cond).strip()
        if p_clean_cond in STANDALONE_CONDITIONS:
            return {"type": "condition", "value": STANDALONE_CONDITIONS[p_clean_cond]}

        # 2. Explicit '<Aspect Name>: <Value>' chip (when not 'Select <Variant>: <Val>')
        if ":" in p_raw and not p_low.startswith("select "):
            parts = p_raw.split(":", 1)
            asp_name = parts[0].strip()
            asp_val = re.sub(r"\s*\(.*\)$", "", parts[1].strip()).strip()
            if asp_name and asp_val:
                return {"type": "aspect", "aspect_name": asp_name, "value": asp_val}

        # 3. Price / Cheaper pivot chip or conversational phrase
        CHEAP_PIVOT_REGEX = (
            r"^(?:(?:show|find|give|get)(?:\s+me)?\s+)?(?:the\s+)?"
            r"(?:cheaper|cheapest|lowest\s*priced?|lower\s*price|more\s+affordable|affordable|budget)"
            r"(?:\s+(?:ones?|options?|deals?|items?|models?|alternatives?))?$"
        )
        if re.search(CHEAP_PIVOT_REGEX, p_low) or p_low in {
            "cheaper", "cheapest", "lowest price", "cheaper one", "cheaper ones",
            "the cheaper one", "show me cheaper ones", "show me the cheaper one",
            "show cheaper options", "cheaper options", "make it cheaper"
        }:
            return {"type": "price_pivot", "price_preference": "reasonable", "sort": "price"}

        # 3B. Premium / Expensive pivot
        PREMIUM_PIVOT_REGEX = (
            r"^(?:(?:show|find|give|get)(?:\s+me)?\s+)?(?:the\s+)?"
            r"(?:expensive|priciest|most\s+expensive|higher\s*price|highest\s*price|premium|high\s*end)"
            r"(?:\s+(?:ones?|options?|deals?|items?|models?|alternatives?))?$"
        )
        if re.search(PREMIUM_PIVOT_REGEX, p_low) or p_low in {
            "expensive", "priciest", "highest price", "premium"
        }:
            return {"type": "price_pivot", "price_preference": "premium", "sort": "-price"}

        # 3C. Rating / Reputation pivot ('rated wise', 'highest rated', 'top rated')
        RATING_PIVOT_REGEX = (
            r"^(?:(?:show|find|give|get)(?:\s+me)?\s+)?(?:the\s+)?"
            r"(?:highest\s*rated|top\s*rated|best\s*rated|rated\s*wise|rating\s*wise)"
            r"(?:\s+(?:ones?|options?|deals?|items?|models?|alternatives?))?$"
        )
        if re.search(RATING_PIVOT_REGEX, p_low) or p_low in {
            "rated wise", "rating wise", "highest rated", "top rated"
        }:
            return {"type": "rating_pivot", "sort": "best_match", "authorized_seller": True}

        # 3D. Free Shipping / Returns Toggles ('Free Shipping', 'Free Shipping Only', 'Returns Accepted')
        if re.search(r"^(?:(?:show|only|with)\s+)?free\s+shipping(?:\s+only)?$", p_low):
            return {"type": "toggle", "field": "free_shipping", "value": True}
        if re.search(r"^(?:(?:show|only|with)\s+)?(?:free\s+returns?|returns?\s+accepted)$", p_low):
            return {"type": "toggle", "field": "returns_accepted", "value": True}

        # 3E. Price Ceiling Chip / Conversational Cap ('Under $50', 'Under 40 dollars', 'Budget 35')
        m_price = re.search(r"(?:under|below|less\s+than|max|budget|\$)\s*(\d+(?:\.\d+)?)\s*(?:dollars?|bucks?)?", p_low)
        if m_price:
            try:
                p_val = float(m_price.group(1))
                return {"type": "price_cap", "value": p_val}
            except (ValueError, TypeError):
                pass

        # 4. Match against pending_slot offered_options
        pending_slot = active_state.get("pending_slot")
        if isinstance(pending_slot, dict):
            slot_type = pending_slot.get("slot_type")
            asp_name = pending_slot.get("aspect_name") or pending_slot.get("field")
            offered = [str(opt).strip() for opt in (pending_slot.get("offered_options") or []) if str(opt).strip()]
            matched_opt = None
            # Pass 1: exact or word-boundary substring match (prevents "16 GB" matching "8 GB" on shared unit)
            for opt_str in offered:
                opt_low = opt_str.lower()
                if opt_low == p_clean_cond or re.search(rf"(?<!\w){re.escape(opt_low)}(?!\w)", p_low):
                    matched_opt = opt_str
                    break
            # Pass 2: fuzzy word-overlap fallback only if all numeric tokens match
            if not matched_opt:
                p_words = re.findall(r"[a-z0-9]+", p_low)
                p_nums = {w for w in p_words if w.isdigit()}
                if p_words:
                    for opt_str in offered:
                        opt_low = opt_str.lower()
                        opt_words = [w for w in re.findall(r"[a-z0-9]+", opt_low) if w not in {"a", "an", "the", "size", "for", "in"}]
                        opt_nums = {w for w in opt_words if w.isdigit()}
                        if opt_nums and not opt_nums.issubset(p_nums):
                            continue
                        if opt_words:
                            hits = 0
                            for ow in opt_words:
                                for pw in p_words:
                                    if pw == ow:
                                        hits += 1
                                        break
                                    if len(ow) >= 4 and len(pw) >= 4 and abs(len(ow) - len(pw)) <= 2:
                                        diff = sum(1 for a, b in zip(ow, pw) if a != b) + abs(len(ow) - len(pw))
                                        if diff <= 2:
                                            hits += 1
                                            break
                            if hits >= max(1, (len(opt_words) + 1) // 2):
                                matched_opt = opt_str
                                break
            if matched_opt:
                if slot_type == "condition":
                    return {"type": "condition", "value": matched_opt}
                elif asp_name:
                    return {"type": "aspect", "aspect_name": asp_name, "value": matched_opt}
                else:
                    return {"type": "preference", "value": matched_opt}

        # 5. Match against unexplored_aspects sample_values
        for ua in (active_state.get("unexplored_aspects") or []):
            ua_name = ua.get("aspect_name")
            for sv in (ua.get("sample_values") or []):
                sv_str = str(sv).strip()
                if sv_str and len(p_low.split()) <= 4 and (sv_str.lower() == p_clean_cond or sv_str.lower() in p_low):
                    return {"type": "aspect", "aspect_name": ua_name, "value": sv_str}

        return None

    @classmethod
    def is_refinement(cls, prompt: str, active_state: Optional[Dict[str, Any]]) -> bool:
        """Determines if the prompt is a follow-up constraint refinement on previous search."""
        if not active_state or not active_state.get("search_query"):
            return False

        # Check if user is replying to a conversational slot/chip recommendation
        if cls.resolve_conversational_slot_reply(prompt, active_state) is not None:
            return True

        # If it's an action, open, or cart intent, it's not a search refinement
        if (cls.is_view_cart_intent(prompt) or 
            cls.is_select_and_open_intent(prompt, active_state) or 
            cls.is_add_to_cart_intent(prompt) or 
            cls.is_buy_checkout_intent(prompt) or
            cls.is_make_offer_intent(prompt) or
            cls.is_dialog_action_intent(prompt)):
            return False

        p_lower = prompt.lower().strip()
        prev_q = (active_state.get("search_query") or "").lower()

        # GUARD 1: If user explicitly starts with a search starter phrase ("find ...", "search for ...", "look for ...", "show me ...")
        # and it's NOT an aspect selection (e.g. "find the cheaper one"), it is a BRAND NEW search, NEVER a refinement!
        for trig in cls.SEARCH_STARTERS:
            if re.search(trig, p_lower):
                if not any(bool(re.search(pat, p_lower)) for pat in cls.SELECT_OPEN_PATTERNS) and cls.extract_target_index(p_lower) is None:
                    # Do not treat as brand new search if prompt is a relative refinement, price/rating pivot
                    if re.search(r"\b(?:cheaper|cheapest|lowest\s*price|lower\s*price|more\s+affordable|affordable|budget|expensive|priciest|rated\s*wise|rating\s*wise)\b", p_lower):
                        continue
                    if any(bool(re.search(r_trig, p_lower)) for r_trig in cls.REFINEMENT_TRIGGERS):
                        continue
                    return False

        # GUARD 1A: If user specifies a full product model or mentions a product noun with multiple descriptive words,
        # it is a complete, self-contained product search, NEVER a refinement!
        has_prod_noun = cls.contains_product_noun(p_lower)
        if has_prod_noun and len(p_lower.split()) >= 3:
            return False

        # Stop words / modifier keywords that do NOT define a brand or product subject
        STOP_MODIFIERS = {
            "under", "below", "max", "maximum", "less", "than", "make", "it", "only", "show", 
            "in", "with", "for", "and", "a", "an", "the", "that", "this", "to", "or", "of", 
            "size", "gb", "tb", "ssd", "ram", "color", "black", "blue", "white", "silver", 
            "gold", "red", "green", "grey", "gray", "new", "used", "refurbished", "cheaper", 
            "cheapest", "lowest", "affordable", "options", "option", "ones", "one", "rated", "wise", "rating",
            "condition", "price", "budget", "around", "about", "filter", "sort", "by", "high", "low",
            "models", "model", "items", "item", "exclude", "without", "processor", "processors", "cpu", "gpu",
            "intel", "amd", "core", "ryzen", "series", "gen", "generation", "windows", "edition", "version", "brand"
        }
        prev_words = set(re.findall(r"\b[a-z0-9]+\b", prev_q))
        curr_words = set(re.findall(r"\b[a-z0-9]+\b", p_lower))

        def _is_spec_word(w: str) -> bool:
            if w in STOP_MODIFIERS or w.isdigit():
                return True
            if re.search(r"^\d+(?:gb|tb|mb|g|k|mhz|ghz)?$", w) or re.search(r"^(?:i[3579]|m[1-4]|rtx|gtx|ssd|hdd|ddr[345]?|ryzen|core|intel|amd)$", w):
                return True
            return False

        curr_subject_words = {w for w in curr_words if not _is_spec_word(w)}
        prev_subject_words = {w for w in prev_words if not _is_spec_word(w)}

        # Dynamic Category Divergence: If prompt resolves to a different category than previous query,
        # it is a BRAND NEW SEARCH across any of eBay's categories!
        try:
            from backend.ebay.category_resolver import CategoryResolver
            curr_cat, _, _ = CategoryResolver.resolve_category_sync(p_lower)
            prev_cat, _, _ = CategoryResolver.resolve_category_sync(prev_q)
            if curr_cat and prev_cat and str(curr_cat) != str(prev_cat):
                return False
        except Exception:
            pass

        # Check explicit refinement triggers FIRST if no conflicting product noun was introduced
        for trig in cls.REFINEMENT_TRIGGERS:
            if re.search(trig, p_lower):
                return True

        # GUARD 4: If there are distinct subject words in current query with ZERO overlap with previous query
        # and no reference pronouns ("that", "this", "it", "these", "those"), it is a new search!
        if curr_subject_words and not (curr_subject_words & prev_subject_words):
            if not any(w in curr_words for w in {"that", "this", "it", "these", "those", "same"}):
                return False

        # Short spec refinement (e.g. "32gb ram", "1tb ssd", "space black")
        words = p_lower.split()
        if len(words) <= 5 and any(k in p_lower for k in ["gb", "tb", "ssd", "ram", "black", "blue", "refurbished", "cheaper", "cheapest", "lowest", "affordable", "rated", "wise"]):
            return True

        if ("that" in words or "this" in words) and any(k in p_lower for k in ["in", "with", "gb", "ram", "ssd"]):
            return True

        return False

    @classmethod
    def merge(cls, active_state, new_constraints):
        """Compatibility adapter preserving all unmentioned requirements."""
        from backend.conversation.patches import merge_extracted
        return merge_extracted(active_state, new_constraints)


class UnifiedContextResolver:
    """
    Unified Conversation and Page-Context Resolver:
    Combines:
    - User message
    - Conversation history
    - Current visible eBay page items (screen_items)
    - Stored search results (candidates / items)
    - Currently selected item / details
    - Active filters and attributes
    - Spatial coordinates / relative layout on mobile screen

    Resolves:
    1. Ambiguity followup (when user was previously asked to clarify between multiple matches)
    2. Spatial / Relative references ("product below Apple Watch", "item above it")
    3. Price comparisons ("cheaper one", "cheapest", "most expensive")
    4. Category / Type Ordinals ("second laptop", "first camera", "second watch")
    5. Standard Ordinals ("first one", "second one")
    6. Visible Screen / Page references ("the item shown on this page", "on my screen")
    7. Color & Attributes ("the black one", "256 GB storage")
    8. Brand / Model / Entity names ("Garmin one", "Sony Alpha a6400")
    9. Conversational references ("this one", "the one I asked about")
    10. Ambiguity detection: Returns multiple candidates if ambiguous so assistant can ask, never guess!
    11. Not-in-results detection: If user names a specific product not in current context, triggers dynamic search!
    """

    COLORS = {
        "black", "blue", "white", "silver", "gold", "red", "green", "grey", "gray", 
        "pink", "purple", "yellow", "orange", "brown", "midnight", "starlight", "space gray"
    }

    @classmethod
    def resolve(cls, prompt, active_state=None, phone_session=None):
        from backend.conversation.references import resolve_reference
        return resolve_reference(prompt, active_state or {})


class ParsedActionPlan:
    """Structured action plan returned by FastActionRouter."""
    def __init__(
        self,
        raw_query: str,
        actions: List[str],
        variant: Optional[Dict[str, str]] = None,
        quantity: Optional[int] = None,
        target_item: Optional[Dict[str, Any]] = None,
        is_compound: bool = False,
        intent: Optional[str] = None,
        all_variants: Optional[Dict[str, Any]] = None
    ):
        self.raw_query = raw_query
        self.actions = actions
        self.variant = variant
        self.quantity = quantity
        self.target_item = target_item
        self.is_compound = is_compound
        self.intent = intent or (actions[0] if actions else "UNKNOWN")
        self.all_variants = all_variants or {}

    def has(self, action: str) -> bool:
        return action in self.actions

    def __repr__(self) -> str:
        return f"<ParsedActionPlan actions={self.actions} variant={self.variant} all_variants={self.all_variants} quantity={self.quantity} is_compound={self.is_compound}>"


class FastActionRouter:
    """Compatibility adapter; action authorization belongs to TurnPolicy."""

    @classmethod
    def parse(cls, prompt, active_state=None, decision=None):
        from backend.conversation.interpreter import interpret_local
        from backend.conversation.policy import TurnPolicy, legacy_plan
        from backend.domain.contracts import RequestContext
        state = active_state or {}
        if decision is None:
            decision = TurnPolicy.decide(prompt, interpret_local(prompt, state), RequestContext(), state)
        return legacy_plan(decision, prompt, state)
