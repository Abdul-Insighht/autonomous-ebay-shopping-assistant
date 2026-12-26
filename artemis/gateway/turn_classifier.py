"""
Stage 1: Turn Intent Classifier & Topic Shift Guard (Version 2.1 Unified).
100% Dynamic, Zero-Hardcoding Architecture powered by eBay Category Taxonomy.
ZERO product dictionaries, ZERO brand lists, ZERO category-specific if-branches.

Classifies incoming utterances into:
1. NEW_INTENT: User introduces a new product category (suspends prior intent).
2. FOLLOWUP_ANSWER: User is answering the currently pending interview question slot.
3. MODIFICATION: User is adjusting an existing constraint on the active product (e.g., brand, budget, specs).
4. DETAIL_QUERY: User asks for specific specifications or details about cached candidates.
5. COMPARE_QUERY: User asks to compare or contrast candidate products.
6. MOBILE_ACTION: User issues a direct mobile screen action (open, select, add to cart, checkout).
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("turn_classifier")


class TurnIntentClassifier:
    """Classifies user messages into discrete shopping actions using universal linguistic grammar
    and live eBay taxonomy category resolution. Zero static product dictionaries.
    """

    @classmethod
    def detect_product_category(cls, query: str) -> Optional[str]:
        """Dynamically identifies product category from user query via eBay taxonomy resolver.
        Zero hardcoded product dictionaries.
        """
        q = (query or "").lower().strip()
        if cls.is_aspect_inquiry(q) or cls.is_mobile_action(q) or cls.is_compare_query(q):
            return None

        # Universal cart / bag inspection is never a product category
        if re.search(r"\b(?:cart|bag|basket)\b", q) and any(w in q for w in ("view", "show", "open", "check", "see", "what", "my", "inspect")):
            return None

        # Universal non-category action and refinement phrases
        NON_CAT_PATTERNS = [
            r"^(?:add\s+to\s+cart|buy\s+(?:it\s+)?now|checkout|(?:view|show|open|check|inspect)\s+(?:my\s+|the\s+)?(?:cart|bag|basket)|view\s+cart|watchlist|make\s+offer)",
            r"^(?:open|view|show|select|tap|click|choose|pick|take|get)\s+(?:the\s+)?(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|#?\d+|this|that|it|deal|item|option|result)",
            r"^(?:make|change|switch|keep|set)\s+it\b",
            r"^(?:the\s+)?(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|top)(?:\s+(?:one|item|option|deal))?$",
            r"^(?:this|that|it)(?:\s+(?:one|item))?$",
            r"^(?:yes|no|ok|okay|sure|cancel|back|go\s+back|next|more|scroll|skip|flexible|you\s+decide)",
            r"^(?:under|below|less\s+than|\$)\s*\$?\d+",
            r"^\d+\s*(?:dollars?|bucks?|[a-zA-Z]+)",
            r"^(?:what|which|how|does|is|are|why)\b",
            r"^(?:tell\s+me\s+more|more\s+details?|more\s+info|specs?)$",
            r"^(?:show\s+me\s+)?(?:popular\s+)?(?:brands?|options?|types?)$",
        ]
        if any(re.search(p, q, re.I) for p in NON_CAT_PATTERNS):
            return None

        from backend.conversation.multilingual import analyze_multilingual_turn
        ml = analyze_multilingual_turn(query or "", has_active_task=True, has_paused_tasks=True)
        if ml.refers_to_previous_task or ml.refers_to_current_task or ml.is_refinement_command:
            return None

        # Clean search starter prepositions to isolate candidate product semantics
        from backend.conversation.interpreter import SEARCH_START
        m = SEARCH_START.match(q)
        target = m.group(1).strip() if m else q
        clean = re.sub(r"^(?:a|an|the|some|any)\s+", "", target, flags=re.I).strip()
        clean = re.sub(r"^(?:fresh|sweet|hot|cold|cheap|affordable|expensive|good|best|great|new|used)\s+", "", clean, flags=re.I).strip()
        clean = re.sub(r"^(?:suggest|recommend|show\s+me|find\s+me|give\s+me|tell\s+me|buy|purchase|get)\s+(?:some\s+|a\s+|an\s+|the\s+)?", "", clean, flags=re.I).strip()
        clean = re.sub(r"\b(?:under|below|less\s+than|above|over|more\s+than|budget(?:\s*of)?|max|min)\s*[\$€£]?\s*(?:\d+(?:\.\d+)?)?\b", " ", clean, flags=re.I)
        clean = re.sub(r"[\$€£]\s*\d+(?:\.\d+)?\b", " ", clean)
        clean = " ".join(clean.split()).strip()

        # Dynamic eBay Taxonomy Category Resolution (Strict Verification Gate, No Blind Slicing)
        if clean:
            try:
                from backend.ebay.category_resolver import CategoryResolver
                eval_dict = CategoryResolver.resolve_category_with_evaluation_sync(clean)
                c_id = eval_dict.get("category_id")
                c_name = eval_dict.get("category_name")
                sel_status = str(eval_dict.get("selection_status") or "").upper()
                selected = eval_dict.get("selected") or {}
                score = selected.get("relevance_score")
                if c_id and c_name and sel_status != "UNAVAILABLE":
                    if isinstance(score, (int, float)):
                        if score >= 0.4:
                            return c_name
                    else:
                        return c_name
            except Exception as exc:
                logger.debug(f"Category resolution skipped for '{clean}': {exc}")

        return None

    @classmethod
    def is_aspect_inquiry(cls, query: str) -> bool:
        """Detects if user is asking for available brands, options, types, or specifications under current category."""
        q = (query or "").lower().strip()
        from backend.conversation.interpreter import SELECTION
        if SELECTION.search(q):
            return False

        # If user specifies price constraints or explicit ratings
        if re.search(r"\b(?:under|below|less\s+than|\$)\s*\d+|\b\d+\s*(?:dollars?|bucks)\b|\b(?:top|best|highest)\s+rated\b", q, re.I):
            return False

        # Any numeric measurement is a specification constraint, not an open inquiry
        if re.search(r"\b\d+\s*[a-zA-Z\"%]+\b", q):
            return False

        INQUIRY_PREFIX = r"\b(?:s(?:h|hu|u)gg?est|sujest|recom+end|show|list|what|which|tell|give|any|availabl[ea])\b"
        ASPECT_WORDS = r"\b(?:brands?|brnad|brnads?|options?|makes?|manufacturers?|types?|categories|specifications)\b"

        if re.search(ASPECT_WORDS, q, re.I):
            if re.search(INQUIRY_PREFIX, q, re.I) or "?" in q or re.fullmatch(r"^(?:the\s+)?(?:brands?|options?|types?)$", q, re.I):
                return True

        return False

    @classmethod
    def is_mobile_action(cls, query: str, active_items: Optional[List[Dict[str, Any]]] = None) -> bool:
        """Determines if user command is a direct mobile screen action.
        - Demonstratives ('I want this one', 'this one', 'take this')
        - Ordinals ('I want the first one', 'open the second one', 'select option 1')
        - Partial / Full Title matching against candidate items on screen
        - Direct cart, buy, watchlist, offer, scroll actions.
        """
        q = (query or "").lower().strip()
        clean_q = re.sub(r"[^\w\s#$]", " ", q).strip()

        PATTERNS = [
            r"\b(?:open|view|show|select|tap|click|choose|pick|take|get|i\s+want|want|i\s+like|like)\s+(?:the\s+)?(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|1st|2nd|3rd|4th|5th|last|#?\d+)(?:\s+(?:one|item|result|option|deal|listing))?\b",
            r"\b(?:open|view|select|tap|choose|pick|take|get|i\s+want|want|i\s+like|like)\s+(?:this|that)(?:\s+(?:one|item|option|deal|listing))?\b",
            r"^(?:this|that|it)(?:\s+(?:one|item))?$",
            r"^(?:the\s+)?(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|top)(?:\s+(?:one|item|option|deal))?$",
            r"\b(?:add\s+to\s+cart|buy\s+(?:it\s+)?now|checkout|(?:view|show|open|check|inspect)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:cart|bag|basket)|view\s+cart|add\s+to\s+watchlist|make\s+(?:an\s+)?offer)\b",
            r"\b(?:scroll|go\s+back|next\s+page)\b",
            r"\b(?:open|show|view|select|take|choose|pick)\s+(?:the\s+)?(?:cheaper|cheapest|most\s*expensive|priciest|highest\s*rated|top\s*rated)\s+(?:one|item|option|deal)?\b",
            r"^(?:the\s+)?(?:cheaper|cheapest|highest\s*rated|top\s*rated)(?:\s+(?:one|item|option))?$",
        ]
        if any(re.search(p, q) for p in PATTERNS):
            return True

        if active_items:
            ACTION_STOP_WORDS = {
                "open", "show", "view", "select", "take", "choose", "pick", "get", "i", "want", "like",
                "the", "a", "an", "this", "that", "it", "one", "deal", "item", "option", "listing", "product",
                "please", "can", "you", "me", "now", "buy"
            }
            tokens = [w for w in clean_q.split() if len(w) > 1 and w not in ACTION_STOP_WORDS]
            if tokens:
                for it in active_items:
                    t_low = (it.get("title") or "").lower()
                    if all(tok in t_low for tok in tokens):
                        return True
                    clean_phrase = " ".join(tokens)
                    if clean_phrase in t_low:
                        return True
                    if len(tokens) >= 2 and sum(1 for tok in tokens if tok in t_low) >= len(tokens) * 0.7:
                        return True

        return False

    @classmethod
    def is_compare_query(cls, query: str) -> bool:
        """Universally detects if user is asking to compare or contrast candidate items."""
        q = (query or "").lower().strip()
        PATTERNS = [
            r"\b(?:compare|comparison|versus|vs\.?)\b",
            r"\bwhich\s+(?:one\s+)?is\s+[a-zA-Z]+\b",
            r"\bwhat(?:'s|\s+is)\s+the\s+difference\b",
            r"\bwhich\s+(?:one\s+)?has\s+[a-zA-Z]+\b",
        ]
        return any(re.search(p, q) for p in PATTERNS)

    @classmethod
    def is_detail_query(cls, query: str) -> bool:
        """Universally detects if user is asking for specific specifications or details about an item."""
        q = (query or "").lower().strip()
        PATTERNS = [
            r"\b(?:tell\s+me\s+more|more\s+details?|more\s+info|specs?|specifications?)\b",
            r"\bwhat(?:'s|\s+is)\s+the\s+([a-zA-Z0-9\s/&'-]{2,25})\b",
            r"\bdoes\s+it\s+(?:have|come\s+with|support|include)\b",
            r"\bhow\s+[a-zA-Z]+\s+is\s+(?:it|this)\b",
            r"\bis\s+(?:it|this)\s+(?:good|new|refurbished|used|authentic|original)\b",
        ]
        return any(re.search(p, q) for p in PATTERNS)

    @classmethod
    def is_modification(cls, query: str, active_product: Optional[str]) -> bool:
        """Universally detects if user is adjusting an existing search constraint."""
        q = (query or "").lower().strip()
        MOD_PATTERNS = [
            r"\b(?:instead|rather|actually|change(?:\s+to)?|switch(?:\s+to)?|prefer|make\s+it)\b",
            r"\b(?:show\s+me|find|only|with|under|less\s+than)\b.*(?:\$|\b[a-zA-Z]+\b|\brated\b|\bcheaper\b|\bcheap\b)",
            r"^\$?\d+(?:\.\d+)?$",
            r"^(?:under|below|less\s+than|\$)\s*\$?\d+",
            r"^(?:show\s+)?(?:cheaper|cheapest|lowest\s+price|top\s+rated|best\s+rated)(?:\s+options?|\s+ones?)?$",
        ]
        if any(re.search(p, q) for p in MOD_PATTERNS):
            return True

        # Universal single-attribute or brand refinement (any 2-30 character word/phrase)
        if re.fullmatch(r"^[a-zA-Z0-9\s\-]{2,30}$", q):
            if not any(w in q for w in ("cart", "buy", "checkout", "back", "first", "second", "third", "search", "find", "what", "which", "how")):
                return True
        return False

    @classmethod
    def matches_pending_slot(cls, query: str, pending_slot: Optional[Dict[str, Any]]) -> Tuple[bool, Optional[str]]:
        """Matches user input against an open interview question slot."""
        if not pending_slot:
            return False, None
        q = (query or "").lower().strip()
        offered_options = pending_slot.get("offered_options") or []
        for opt in offered_options:
            opt_clean = re.sub(r"[^a-zA-Z0-9\s]", "", str(opt).lower()).strip()
            if opt_clean in q or any(w in q for w in opt_clean.split() if len(w) > 3):
                return True, str(opt)

        slot_type = pending_slot.get("slot_type", "")
        if slot_type in ("budget", "price", "price_ceiling"):
            m = re.search(r"(?:under|below|less\s+than|\$)\s*([\d,]+)", q)
            if m:
                return True, m.group(1).replace(",", "")

        # Universal linguistic use-case detection
        from artemis.ai.conversational_advisor import ConversationalAdvisor
        extracted_uc = ConversationalAdvisor.detect_use_case(q)
        if extracted_uc:
            return True, extracted_uc

        return False, None

    @classmethod
    def classify(cls, query, active_intent=None, pending_slot=None, active_items=None):
        """Compatibility facade for the authoritative, pure turn policy."""
        from backend.conversation.interpreter import interpret_local
        from backend.conversation.policy import TurnPolicy, legacy_metadata
        from backend.domain.contracts import RequestContext
        state = dict(active_intent or {})
        state["pending_slot"] = pending_slot
        state["items"] = active_items or []
        return legacy_metadata(TurnPolicy.decide(query, interpret_local(query, state), RequestContext(), state))
