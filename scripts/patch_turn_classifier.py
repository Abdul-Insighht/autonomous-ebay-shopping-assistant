import re

with open('artemis/gateway/turn_classifier.py', 'r', encoding='utf-8') as f:
    content = f.read()

# Normalize CRLF to LF for reliable search and replace
has_crlf = '\r\n' in content
content_lf = content.replace('\r\n', '\n')

old_is_mobile = '''    @classmethod
    def is_mobile_action(cls, query: str) -> bool:
        q = (query or "").lower().strip()
        PATTERNS = [
            r"\\b(?:open|view|show|select|tap|click)(?:\\s+the)?\\s+(?:first|second|third|fourth|fifth|last|#?\\d+)(?:\\s+(?:one|item|result|option))?\\b",
            r"\\b(?:open|view|select|tap)\\s+(?:this|that)(?:\\s+(?:one|item))?\\b",
            r"\\b(?:add\\s+to\\s+cart|buy\\s+(?:it\\s+)?now|checkout|view\\s+cart)\\b",
            r"\\b(?:scroll|go\\s+back|next\\s+page)\\b",
        ]
        return any(re.search(p, q) for p in PATTERNS)'''

new_is_mobile = '''    @classmethod
    def is_aspect_inquiry(cls, query: str) -> bool:
        """Detects if user is asking for available brands, options, types, or specifications under the current category."""
        q = (query or "").lower().strip()
        PATTERNS = [
            r"\\b(?:suggest|show|list|recommend|what|which|tell\\s+me)\\s+(?:some\\s+|any\\s+|available\\s+)?(?:brands?|brnad|brnads|options?|makes?|manufacturers?|models?|types?)\\b",
            r"\\b(?:what|which)\\s+brands?\\s+(?:are\\s+available|do\\s+you\\s+have|can\\s+i\\s+(?:choose|pick))\\b",
            r"\\b(?:available\\s+)?(?:brands?|brnad|brnads)\\b",
            r"\\b(?:suggest|recommend)\\s+(?:some\\s+)?(?:popular\\s+)?brands?\\b",
            r"\\b(?:what\\s+are\\s+the\\s+options|show\\s+options)\\b",
        ]
        return any(re.search(p, q) for p in PATTERNS)

    @classmethod
    def is_mobile_action(cls, query: str, active_items: Optional[List[Dict[str, Any]]] = None) -> bool:
        """
        Determines if user command is a direct mobile screen action:
        - Demonstratives ('I want this one', 'this one', 'take this')
        - Ordinals ('I want the first one', 'open the second one', 'select option 1')
        - Partial / Half Title matching against candidate items on screen ('The Pavilion one', '840 G7', 'EliteBook')
        - Direct cart, buy, watchlist, offer, scroll actions.
        """
        q = (query or "").lower().strip()
        clean_q = re.sub(r"[^\\w\\s#$]", " ", q).strip()

        PATTERNS = [
            r"\\b(?:open|view|show|select|tap|click|choose|pick|take|get|i\\s+want|want|i\\s+like|like)\\s+(?:the\\s+)?(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|1st|2nd|3rd|4th|5th|last|#?\\d+)(?:\\s+(?:one|item|result|option|deal|listing))?\\b",
            r"\\b(?:open|view|select|tap|choose|pick|take|get|i\\s+want|want|i\\s+like|like)\\s+(?:this|that)(?:\\s+(?:one|item|option|deal|listing))?\\b",
            r"^(?:this|that|it)(?:\\s+(?:one|item))?$",
            r"^(?:the\\s+)?(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|top)(?:\\s+(?:one|item|option|deal))?$",
            r"\\b(?:add\\s+to\\s+cart|buy\\s+(?:it\\s+)?now|checkout|view\\s+cart|add\\s+to\\s+watchlist|make\\s+(?:an\\s+)?offer)\\b",
            r"\\b(?:scroll|go\\s+back|next\\s+page)\\b",
            r"\\b(?:open|show|view|select|take|choose|pick)\\s+(?:the\\s+)?(?:cheaper|cheapest|most\\s*expensive|priciest|highest\\s*rated|top\\s*rated)\\s+(?:one|item|option|deal)?\\b",
            r"^(?:the\\s+)?(?:cheaper|cheapest|highest\\s*rated|top\\s*rated)(?:\\s+(?:one|item|option))?$",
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

        return False'''

assert old_is_mobile in content_lf, "old_is_mobile target not found in turn_classifier.py"
content_lf = content_lf.replace(old_is_mobile, new_is_mobile)

old_classify = '''    @classmethod
    def classify(
        cls,
        query: str,
        active_intent: Optional[Dict[str, Any]] = None,
        pending_slot: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Main Gate: Determines turn message type across all 6 production types.
        """
        clean_q = (query or "").strip()
        detected_cat = cls.detect_product_category(clean_q)
        active_cat = (active_intent or {}).get("product_category")
        active_intent_id = (active_intent or {}).get("intent_id")

        # 0. RESUME_INTENT: Explicit request to resume suspended intent (e.g. "Back to running shoes")
        resume_match = re.search(r"\\b(?:back\\s+to|return\\s+to|switch\\s+back\\s+to)\\s+([a-zA-Z0-9\\s]+)\\b", clean_q, re.I)
        if resume_match:
            target_phrase = resume_match.group(1).strip()
            return {
                "message_type": "RESUME_INTENT",
                "target_intent_id": None,
                "confidence": 0.95,
                "reason": f"User explicitly requested resuming '{target_phrase}'",
                "detected_product": target_phrase,
                "is_topic_shift": False,
            }

        # 1. MOBILE_ACTION: Direct physical action
        if cls.is_mobile_action(clean_q):
            return {
                "message_type": "MOBILE_ACTION",
                "target_intent_id": active_intent_id,
                "confidence": 0.95,
                "reason": "Direct user navigation or cart action",
                "detected_product": active_cat,
                "is_topic_shift": False,
            }'''

new_classify = '''    @classmethod
    def classify(
        cls,
        query: str,
        active_intent: Optional[Dict[str, Any]] = None,
        pending_slot: Optional[Dict[str, Any]] = None,
        active_items: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Main Gate: Determines turn message type across production types.
        """
        clean_q = (query or "").strip()
        detected_cat = cls.detect_product_category(clean_q)
        active_cat = (active_intent or {}).get("product_category")
        active_intent_id = (active_intent or {}).get("intent_id")

        # 0. RESUME_INTENT: Explicit request to resume suspended intent (e.g. "Back to running shoes")
        resume_match = re.search(r"\\b(?:back\\s+to|return\\s+to|switch\\s+back\\s+to)\\s+([a-zA-Z0-9\\s]+)\\b", clean_q, re.I)
        if resume_match:
            target_phrase = resume_match.group(1).strip()
            return {
                "message_type": "RESUME_INTENT",
                "target_intent_id": None,
                "confidence": 0.95,
                "reason": f"User explicitly requested resuming '{target_phrase}'",
                "detected_product": target_phrase,
                "is_topic_shift": False,
            }

        # 1. MOBILE_ACTION: Direct physical action, demonstrative, ordinal, or partial title match
        if cls.is_mobile_action(clean_q, active_items=active_items):
            return {
                "message_type": "MOBILE_ACTION",
                "target_intent_id": active_intent_id,
                "confidence": 0.96,
                "reason": "Direct user navigation, item selection, or cart action",
                "detected_product": active_cat,
                "is_topic_shift": False,
            }

        # 1B. ASPECT_INQUIRY: Asking for available brands, options, or specifications under current product
        if cls.is_aspect_inquiry(clean_q):
            target_prod = active_cat or detected_cat
            return {
                "message_type": "ASPECT_INQUIRY",
                "target_intent_id": active_intent_id,
                "confidence": 0.95,
                "reason": f"User asks for available brands or options on '{target_prod}'",
                "detected_product": target_prod,
                "target_aspect": "Brand",
                "is_topic_shift": False,
            }'''

assert old_classify in content_lf, "old_classify target not found in turn_classifier.py"
content_lf = content_lf.replace(old_classify, new_classify)

if has_crlf:
    final_content = content_lf.replace('\n', '\r\n')
else:
    final_content = content_lf

with open('artemis/gateway/turn_classifier.py', 'w', encoding='utf-8') as f:
    f.write(final_content)

print("Patch applied successfully to turn_classifier.py")

