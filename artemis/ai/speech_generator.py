import re
from typing import Any, Dict, List
import httpx
from artemis.core.config import settings
from artemis.core.logger import get_logger

logger = get_logger("speech_generator")

class SpeechGenerator:
    """Stage 6: Friendly, Consultative Voice Synthesis Engine.
    Speaks like an expert personal shopping concierge explaining WHY an item is recommended.
    """
    
    @classmethod
    def _clean_title_for_speech(cls, title: str) -> str:
        # Simplify long eBay titles for natural speech across any product category
        clean = re.sub(r"\b(READ|NIB|BNIB|MINT|OEM|NEW|UNLOCKED|AUTHENTIC|GENUINE|SEALED)\b", "", title, flags=re.I)
        clean = re.sub(r"\s+[-–—]\s+.*$", "", clean)  # strip subtitle after spaced dash
        clean = re.sub(r"[:|].*$", "", clean)  # strip subtitles after colon or pipe
        clean = " ".join(clean.split()).strip()
        words = clean.split()
        short = " ".join(words[:6]) if len(words) > 6 else clean
        short = re.sub(r"\s+\b(?:with|for|and|in|at|by|to|on|of)\b\s*$", "", short, flags=re.I)
        short = re.sub(r"[\s,\-–—&/|:]+$", "", short).strip()
        return short or "Item"

    @classmethod
    def _build_friendly_template(cls, search_result: Dict[str, Any], constraints: Dict[str, Any]) -> str:
        items = search_result.get("items", [])
        query = search_result.get("query", "items")
        max_budget = constraints.get("price_max")
        
        if not items:
            if max_budget:
                return (
                    f"I searched eBay for {query}, but couldn't find any verified listings under ${int(max_budget)}. "
                    f"Would you like me to raise the budget a bit, or consider very good used condition?"
                )
            req_b = constraints.get("brand") or (constraints.get("aspect_filters") or {}).get("Brand")
            if req_b:
                return (
                    f"I couldn't find any verified listings for {query} on eBay right now. "
                    f"Would you like me to check other conditions or price ranges for {req_b if isinstance(req_b, str) else req_b[0]}?"
                )
            return (
                f"I couldn't find any verified listings for {query} on eBay right now. "
                f"Would you like me to try different specifications or brands?"
            )
            
        top = items[0]
        top_title = cls._clean_title_for_speech(top.get("title", "Item"))
        top_price = float(top.get("price", {}).get("value", 0.0))
        top_seller = top.get("seller", {}) or {}
        raw_pct = top_seller.get("feedbackPercentage")
        raw_reviews = top_seller.get("feedbackScore")
        seller_pct = float(raw_pct) if raw_pct is not None else None
        review_count = int(raw_reviews) if raw_reviews is not None else None

        runner = items[1] if len(items) > 1 else None
        runner_title = cls._clean_title_for_speech(runner.get("title", "Alternative")) if runner else ""
        runner_price = float((runner.get("price") or {}).get("value", 0.0)) if runner else 0.0

        # Real attributes extracted from live item data
        top_cond = top.get("condition") or "Verified"
        top_shipping = "with free shipping" if any(
            float(opt.get("shippingCost", {}).get("value", 1.0)) == 0.0
            for opt in top.get("shippingOptions", [])
        ) else ""
        seller_name = top_seller.get("username") or "this seller"
        
        # Build varied seller reputation phrase strictly from real seller data
        if seller_pct is not None and review_count is not None and review_count >= 1000:
            seller_phrase = f"from {seller_name} ({seller_pct:.1f}% positive)"
        elif seller_pct is not None:
            seller_phrase = f"from {seller_name} ({seller_pct:.1f}% positive)"
        else:
            seller_phrase = f"from {seller_name}"

        # Price preference check
        price_pref = constraints.get("price_preference")
        if not price_pref:
            if constraints.get("sort") == "price":
                price_pref = "reasonable"
            elif constraints.get("sort") == "-price":
                price_pref = "premium"

        # Deterministic style index based on product title hash for variety across queries
        h = sum(ord(c) for c in top_title)
        style = h % 4

        # Real shipping highlight
        shipping_tag = "with free shipping" if top_shipping else ""

        if price_pref in ("reasonable", "cheap"):
            if style == 0:
                return f"I've opened the most affordable verified deal on your screen: the {top_title} at ${top_price:.2f} in {top_cond} condition, {seller_phrase}. Say 'add to cart' or 'buy it now' to continue."
            elif style == 1:
                return f"Here is the best budget value on your screen: the {top_title} for ${top_price:.2f} {shipping_tag}. The {runner_title} is also available at ${runner_price:.2f} if you want to compare."
            elif style == 2:
                return f"I pulled up the lowest verified price on your screen: the {top_title} at ${top_price:.2f} {seller_phrase}. You can review its details and proceed on your phone."
            else:
                return f"Opened the standout reasonable deal on your phone: the {top_title} at ${top_price:.2f}. Say 'buy it now' or 'check the second one' to see alternatives."

        elif price_pref in ("premium", "higher_rate", "expensive"):
            if style == 0:
                return f"I've opened the top-tier premium selection on your screen: the {top_title} for ${top_price:.2f} in {top_cond} condition, {seller_phrase}. Say 'add to cart' or 'buy it now' to proceed."
            elif style == 1:
                return f"Opened the flagship model for you: the {top_title} at ${top_price:.2f}, while the {runner_title} is available at ${runner_price:.2f}. You can review its details and proceed on your phone."
            elif style == 2:
                return f"Here is the top high-end verified pick on your screen: the {top_title} at ${top_price:.2f} {seller_phrase}. Say 'buy it now' whenever you're ready."
            else:
                return f"Displaying the top-spec selection: the {top_title} at ${top_price:.2f}. Say 'add to cart' or 'check the second one' to see another option."

        else:
            if style == 0:
                return f"I've opened the standout verified pick on your screen: the {top_title} for ${top_price:.2f} in {top_cond} condition, {seller_phrase} {shipping_tag}. Say 'add to cart' or 'buy it now' to continue."
            elif style == 1:
                return f"Opened the top verified value pick on your phone: the {top_title} at ${top_price:.2f} from {seller_name}. The {runner_title} is also available at ${runner_price:.2f} if you want to compare."
            elif style == 2:
                return f"The standout verified deal is now open on your phone: the {top_title} priced at ${top_price:.2f} {seller_phrase}. Say 'add to cart', 'buy it now', or 'check second one'."
            else:
                return f"Here is the top verified recommendation on your screen: the {top_title} for ${top_price:.2f} ({top_cond}). Say 'buy it now' or 'check the second one' to explore alternatives."

    @classmethod
    async def generate_response_async(cls, search_result: Dict[str, Any], constraints: Dict[str, Any]) -> str:
        """Uses Gemini Flash if available to create a personalized, contextual shopping concierge response."""
        items = search_result.get("items", [])
        if not items:
            return cls._build_friendly_template(search_result, constraints)
            
        if settings.GEMINI_API_KEY:
            try:
                top_items_summary = []
                for it in items[:3]:
                    top_items_summary.append({
                        "title": it.get("title"),
                        "price": it.get("price", {}).get("value"),
                        "condition": it.get("condition"),
                        "seller_rating": it.get("seller", {}).get("feedbackPercentage"),
                        "seller_reviews": it.get("seller", {}).get("feedbackScore"),
                    })
                    
                price_pref = constraints.get("price_preference")
                if not price_pref:
                    if constraints.get("sort") == "price":
                        price_pref = "reasonable"
                    elif constraints.get("sort") == "-price":
                        price_pref = "premium"
                
                pref_instruction = ""
                if price_pref in ("reasonable", "cheap"):
                    pref_instruction = "The user requested affordable/budget options. Highlight why this is the most reasonable value!\n"
                elif price_pref in ("premium", "higher_rate", "expensive"):
                    pref_instruction = "The user requested top-end/premium options. Highlight why this is a flagship top-tier choice!\n"

                prompt = (
                    "You are a friendly, conversational, and expert personal shopping concierge for eBay. "
                    "The two-way conversation operates strictly in English. You must speak exclusively in standard, natural English. "
                    "The assistant has just opened the top verified pick directly on the user's phone screen. "
                    "In 2 natural, conversational sentences, speak to the user via audio voice. "
                    "State the exact price with cents (e.g. '$139.99') and the seller rating of the item now open on their screen. "
                    f"{pref_instruction}"
                    "Mention that this verified item is available on their phone screen. "
                    "Follow the Conservative, Proactive Response Policy: complete the requested task first, "
                    "recommend the best match factually, and do NOT offer unnecessary next-step choices "
                    "like 'Would you like me to...' or 'Should I compare...'. Let the user review the item on their phone.\n\n"
                    f"User Request: {search_result.get('query')}\n"
                    f"Top Verified Listings: {top_items_summary}"
                )
                
                from backend.ai.llm_gateway import LLMTaskTier, llm_gateway
                llm_resp = await llm_gateway.generate(
                    system_prompt="",
                    user_prompt=prompt,
                    tier=LLMTaskTier.FAST,
                    temperature=0.4,
                    max_tokens=150,
                    allow_openai_fallback=False,
                    caller="speech_generator",
                )
                if llm_resp and llm_resp.text:
                    return llm_resp.text
            except Exception as e:
                logger.debug(f"Gemini speech generation overall fallback: {e}")
                
        return cls._build_friendly_template(search_result, constraints)

    @classmethod
    def generate_response(cls, search_result: Dict[str, Any], constraints: Dict[str, Any]) -> str:
        """Synchronous friendly fallback engine."""
        return cls._build_friendly_template(search_result, constraints)

speech_generator = SpeechGenerator()
