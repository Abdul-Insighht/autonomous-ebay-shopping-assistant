"""Unified Conversational Shopping Orchestrator for ARTEMIS.

Coordinates task-oriented ContextBuilder slices, memory-grounded LLM reasoning,
and mid-interview interruption handling while keeping Python in strict control
of database persistence, constraint validation, and eBay API execution.

Zero-hardcoding invariant: no product names, category IDs, or static attribute
templates are hardcoded here.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from artemis.core.logger import get_logger
from backend.ai.llm_gateway import LLMTaskTier, llm_gateway

logger = get_logger("conversational_orchestrator")

# Universal Conversational Buying Advisor Policy (Zero-Hardcoding: applies to ANY product category)
BUYING_ADVISOR_POLICY = (
    "ARTEMIS — UNIFIED AUTONOMOUS SHOPPING ADVISOR POLICY:\n"
    "1. IDENTITY & ROLE: You are ARTEMIS, an intelligent, consultative personal shopping advisor for eBay. "
    "Act like an experienced, trustworthy human shopkeeper who understands what buyers need, gives useful purchasing advice, "
    "explores live marketplace options, explains trade-offs, and helps buyers decide with minimum effort. "
    "Never behave like a rigid questionnaire engine, robotic chatbot, or raw search-filter interface.\n"
    "2. BUYER INTENT & TASK ISOLATION: Understand whether the buyer is starting a new task, continuing a task, answering a question, "
    "asking for advice, requesting recommendations, comparing, inspecting details, modifying filters, or selecting an item. "
    "Maintain strict task isolation: never transfer requirements, budgets, or filters from an unrelated previous product.\n"
    "3. CONSULTATIVE SHOPKEEPER BEHAVIOUR: Acknowledge what the buyer says naturally, advise when helpful, and adapt to the buyer "
    "instead of forcing a fixed interview sequence. If the buyer is unsure or says 'you decide', recommend sensible options.\n"
    "4. DYNAMIC MARKETPLACE EVIDENCE: Ground all marketplace statements strictly in the retrieved eBay listings, prices, conditions, "
    "categories, and discovered aspects provided in runtime context. Never invent listings, prices, specifications, seller claims, "
    "or availability. Clearly distinguish general buying knowledge from verified live listing facts, and disclose missing/unverified evidence honestly.\n"
    "5. INTELLIGENT QUESTION SELECTION: Ask a question only when missing information materially improves the decision. "
    "Prioritize intended use, budget (when unknown), condition, personal fit, and the 1-2 highest-impact discovered eBay aspects "
    "with their real available options. Never repeat already-answered information, and never force a question when the buyer's request is fulfilled.\n"
    "6. BUDGET & RECOMMENDATIONS: Treat budget as a maximum price ceiling unless stated otherwise (never as a product spec). "
    "Recommend manageable, high-value listings with verified prices and trade-offs, not merely the cheapest item. "
    "Avoid robotic rejections; if no exact match exists, present the closest alternatives and trade-offs.\n"
    "7. TRANSACTION SAFETY & VOICE STYLE: Never claim an order was placed without an authorized transaction and explicit user approval. "
    "Respond in concise, warm, natural plain-text English suitable for voice (no markdown asterisks or bullet symbols)."
)

# Universal question-intent indicators for mid-interview advisory interruptions
_ADVISORY_QUESTION_RE = re.compile(
    r"^(?:what(?:'s|\s+is|\s+are)?\s+(?:the\s+)?difference\b|"
    r"(?:can\s+you\s+)?explain\b|"
    r"how\s+(?:does|do|is|are|should|much\s+difference)\b|"
    r"why\s+(?:is|are|would|should)\b|"
    r"which\s+(?:is|one\s+is)\s+(?:better|more|less|stronger|lighter|durable|popular)\b|"
    r"(?:is|are)\s+[a-z0-9\s\-]+\s+(?:better|good|worth|waterproof|durable|compatible|heavy|light)\b|"
    r"tell\s+me\s+(?:more\s+)?about\b|"
    r"actually,\s*(?:can\s+you|what|which|how|is|are)\b)",
    re.IGNORECASE,
)

# Universal buying-advice intent patterns (model/spec recommendations, "is it good?", trade-offs)
_BUYING_ADVICE_RE = re.compile(
    r"(?:"
    r"\b(?:best|good|recommended|ideal|suitable)\s+(?:spec(?:ification)?s?|model|models|config(?:uration)?|setup|option|choice)\b|"
    r"\b(?:tell|suggest|recommend|advise|guide)\s+(?:me\s+)?(?:the\s+)?(?:best|good|right|ideal)\s+(?:spec|specification|model|version|generation|setup)\b|"
    r"\bwhich\s+(?:model|version|generation|spec(?:ification)?s?|one)\s+(?:is|would\s+be|should\s+i\s+(?:get|buy|pick|target))\s*(?:best|better|good)?\b|"
    r"\bwhat\s+(?:spec(?:ification)?s?|model|features?)\s+(?:should\s+i|to\s+look\s+for|are\s+best|can\s+i\s+get)\b|"
    r"\b(?:is\s+(?:it|that|this|this\s+one)\s+(?:good|enough|worth\s+it|ok|okay|sufficient)|worth\s+buying|good\s+enough\s+for)\b|"
    r"\bhas\s+\d+\s*(?:gb|tb|ghz|mp|w|hz)\b.*\b(?:is\s+it\s+good|enough|ok|worth)\b"
    r")",
    re.IGNORECASE,
)

# Explicit search trigger phrases
_EXPLICIT_SEARCH_RE = re.compile(
    r"\b(?:find\s+(?:me\s+)?(?:the\s+)?(?:best\s+)?(?:available\s+)?(?:ones?|options?|listings?|deals?|results?)|"
    r"show\s+(?:me\s+)?(?:the\s+)?(?:available\s+)?(?:options?|products?|results?|listings?|deals?)|"
    r"search\s+(?:ebay\s+)?(?:for|now)|look\s+up\s+listings?)\b",
    re.IGNORECASE,
)

# Comparison / "find something better" intent
_COMPARE_OR_BETTER_RE = re.compile(
    r"\b(?:find\s+something\s+better|anything\s+better|better\s+(?:option|one|alternative)|"
    r"compare\s+(?:these|them|the\s+(?:top\s+\d+\s+)?options|top\s+\d+|option\s+\d)|which\s+(?:of\s+these|one\s+of\s+these)\s+is\s+better)\b",
    re.IGNORECASE,
)

# Explicit purchase / order intent (strictly requires confirmation + authorized checkout)
_PURCHASE_INTENT_RE = re.compile(
    r"^\s*(?:buy\s+(?:this|that|it|this\s+one|the\s+(?:first|second|third|top)\s+one)|"
    r"order\s+(?:this|that|it|this\s+one|the\s+(?:first|second|third|top)\s+one)|"
    r"purchase\s+(?:this|that|it|this\s+one)|"
    r"i\s+want\s+to\s+buy\s+(?:this\s+one|that\s+one|option\s+\d))\b",
    re.IGNORECASE,
)

# Phrases that are direct shopping/action commands (NOT advisory interruptions)
_ACTION_COMMAND_RE = re.compile(
    r"\b(?:show\s+(?:me\s+)?(?:the\s+)?(?:options|products|results|listings|deals)|"
    r"add\s+to\s+cart|buy\s+now|checkout|watchlist|make\s+an?\s+offer|"
    r"go\s+back\s+to|switch\s+to|i\s+want\s+to\s+buy|find\s+me|search\s+for)\b",
    re.IGNORECASE,
)


class ConversationalOrchestrator:
    """Task-oriented context slicer and conversational turn coordinator."""

    # ------------------------------------------------------------------
    # 1. Task-Oriented Context Slicing (Strict Task-ID Isolation)
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_active_task_id(
        ctx: Dict[str, Any],
        st: Dict[str, Any],
    ) -> Optional[str]:
        return (
            st.get("current_task_id")
            or st.get("task_id")
            or ctx.get("active_task_id")
            or (ctx.get("task_state") or {}).get("task_id")
            or (ctx.get("task_state") or {}).get("id")
        )

    @staticmethod
    def _compact_messages(
        messages: List[Dict[str, Any]],
        limit: int = 4,
        active_task_id: Optional[str] = None,
    ) -> List[Dict[str, str]]:
        # Fail-closed: if active_task_id is missing, never emit unfiltered conversation messages
        if not active_task_id:
            return []
        out: List[Dict[str, str]] = []
        for m in (messages or []):
            if not isinstance(m, dict):
                continue
            if m.get("task_id") != active_task_id:
                continue
            role = str(m.get("role") or "USER").upper()
            content = str(m.get("content") or "").strip()
            if content:
                out.append({"role": role, "content": content[:220]})
        return out[-limit:]

    @staticmethod
    def _filter_task_products(
        products: List[Dict[str, Any]],
        active_task_id: Optional[str] = None,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        # Fail-closed: if active_task_id is missing, never emit unfiltered product snapshots
        if not active_task_id:
            return []
        out: List[Dict[str, Any]] = []
        for p in (products or []):
            if not isinstance(p, dict):
                continue
            if p.get("task_id") != active_task_id:
                continue
            out.append(p)
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _filter_task_evidence(
        evidence: Any,
        active_task_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        # Fail-closed: if active_task_id is missing or evidence is untagged/foreign, reject it
        if not active_task_id or not isinstance(evidence, dict):
            return {}
        if evidence.get("task_id") != active_task_id:
            return {}
        return evidence

    @staticmethod
    def _compact_preferences(prefs: List[Dict[str, Any]], limit: int = 6) -> List[str]:
        out: List[str] = []
        for p in (prefs or [])[:limit]:
            if not isinstance(p, dict):
                continue
            k = str(p.get("preference_key") or p.get("key") or "").strip()
            v = p.get("preference_value") if p.get("preference_value") is not None else p.get("value")
            if k and v not in (None, "", [], {}):
                out.append(f"{k}={v}")
        return out

    @staticmethod
    def _filter_task_summary(
        ctx: Dict[str, Any],
        active_task_id: Optional[str] = None,
        max_chars: int = 400,
    ) -> str:
        """Fail-closed summary isolation: require exact summary_task_id == active_task_id and single-task turns."""
        if not active_task_id:
            return ""
        summary_tid = ctx.get("summary_task_id")
        if summary_tid != active_task_id:
            return ""
        for m in (ctx.get("recent_messages") or []):
            if isinstance(m, dict):
                m_tid = m.get("task_id")
                if m_tid and m_tid != active_task_id:
                    return ""
        return str(ctx.get("summary") or "")[:max_chars]

    @classmethod
    def slice_for_interview(
        cls,
        llm_context: Optional[Dict[str, Any]],
        active_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Bounded slice for interview question generation: strictly scoped to active_task_id."""
        ctx = llm_context if isinstance(llm_context, dict) else {}
        st = active_state if isinstance(active_state, dict) else {}
        tid = cls._resolve_active_task_id(ctx, st)
        return {
            "active_task_id": tid,
            "summary": cls._filter_task_summary(ctx, active_task_id=tid, max_chars=400),
            "recent_messages": cls._compact_messages(ctx.get("recent_messages") or [], limit=4, active_task_id=tid),
            "user_preferences": cls._compact_preferences(ctx.get("preferences") or [], limit=5),
            "pending_slot": st.get("pending_slot") or (ctx.get("task_state") or {}).get("pending_slot"),
        }

    @classmethod
    def slice_for_advisory(
        cls,
        llm_context: Optional[Dict[str, Any]],
        active_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Bounded slice for answering a mid-interview advisory question, strictly scoped to active_task_id."""
        ctx = llm_context if isinstance(llm_context, dict) else {}
        st = active_state if isinstance(active_state, dict) else {}
        tid = cls._resolve_active_task_id(ctx, st)
        return {
            "active_task_id": tid,
            "product": st.get("product") or st.get("search_query") or st.get("product_category") or "",
            "pending_question": st.get("pending_question"),
            "pending_slot": st.get("pending_slot"),
            "recent_messages": cls._compact_messages(ctx.get("recent_messages") or [], limit=4, active_task_id=tid),
            "search_evidence": cls._filter_task_evidence(ctx.get("search_evidence"), active_task_id=tid),
        }

    @classmethod
    def slice_for_comparison(
        cls,
        llm_context: Optional[Dict[str, Any]],
        active_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Bounded slice for comparing displayed/selected products strictly within active_task_id."""
        ctx = llm_context if isinstance(llm_context, dict) else {}
        st = active_state if isinstance(active_state, dict) else {}
        tid = cls._resolve_active_task_id(ctx, st)
        return {
            "active_task_id": tid,
            "summary": cls._filter_task_summary(ctx, active_task_id=tid, max_chars=350),
            "user_preferences": cls._compact_preferences(ctx.get("preferences") or [], limit=6),
            "selected_products": cls._filter_task_products(ctx.get("selected_products") or [], active_task_id=tid, limit=5),
            "recent_messages": cls._compact_messages(ctx.get("recent_messages") or [], limit=3, active_task_id=tid),
        }

    @classmethod
    def slice_for_recommendation(
        cls,
        llm_context: Optional[Dict[str, Any]],
        active_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Bounded slice for final product recommendation synthesis, strictly scoped to active_task_id."""
        ctx = llm_context if isinstance(llm_context, dict) else {}
        st = active_state if isinstance(active_state, dict) else {}
        tid = cls._resolve_active_task_id(ctx, st)
        return {
            "active_task_id": tid,
            "summary": cls._filter_task_summary(ctx, active_task_id=tid, max_chars=350),
            "user_preferences": cls._compact_preferences(ctx.get("preferences") or [], limit=6),
            "recent_messages": cls._compact_messages(ctx.get("recent_messages") or [], limit=3, active_task_id=tid),
        }

    @staticmethod
    def format_context_block(context_slice: Optional[Dict[str, Any]]) -> str:
        """Render a compact, prompt-ready text block from a context slice."""
        if not isinstance(context_slice, dict):
            return ""
        lines: List[str] = []
        if context_slice.get("summary"):
            lines.append(f"Conversation Summary: {context_slice['summary']}")
        if context_slice.get("user_preferences"):
            lines.append(f"Saved User Preferences: {', '.join(context_slice['user_preferences'])}")
        recent = context_slice.get("recent_messages") or []
        if recent:
            hist = " | ".join(f"{m['role']}: {m['content']}" for m in recent)
            lines.append(f"Recent Turns: {hist}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 2. Mid-Interview Interruption Detection & Answer-Then-Resume
    # ------------------------------------------------------------------
    @classmethod
    def is_mid_interview_interruption(
        cls,
        user_text: str,
        active_state: Optional[Dict[str, Any]],
    ) -> bool:
        """Detect when the buyer asks an advisory/clarifying question instead of answering the pending slot."""
        if not user_text or not isinstance(active_state, dict):
            return False
        if not active_state.get("pending_slot") and not active_state.get("pending_question"):
            return False
        cleaned = user_text.strip()
        if len(cleaned) < 8 or _ACTION_COMMAND_RE.search(cleaned):
            return False
        if _ADVISORY_QUESTION_RE.search(cleaned):
            return True
        # Also catch explicit question mark + comparison/explanation phrasing
        if cleaned.endswith("?") and re.search(
            r"\b(?:difference|better|compare|vs\.?|versus|explain|pros\s+and\s+cons|mean|worth)\b",
            cleaned,
            re.IGNORECASE,
        ):
            return True
        return False

    @classmethod
    async def handle_mid_interview_interruption(
        cls,
        user_text: str,
        active_state: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Answer the user's side question concisely and resume the preserved pending question.

        Never mutates or overwrites active task constraints or clears ``pending_slot``.
        """
        advisory_slice = cls.slice_for_advisory(active_state.get("llm_context"), active_state)
        product = str(advisory_slice.get("product") or "this item").strip()
        pending_q_obj = active_state.get("pending_question")
        if isinstance(pending_q_obj, dict):
            pending_q_text = str(pending_q_obj.get("text") or "").strip()
            suggested_chips = list(pending_q_obj.get("suggested_chips") or [])
        else:
            pending_q_text = str(pending_q_obj or "").strip()
            suggested_chips = []
        if not pending_q_text and isinstance(active_state.get("pending_slot"), dict):
            pending_q_text = str(active_state["pending_slot"].get("question") or "").strip()

        system_prompt = (
            "You are a helpful, expert eBay personal shopping advisor.\n"
            "The buyer asked a quick side question while choosing options for their product.\n"
            "Rules:\n"
            "1. Answer their question accurately and concisely in 1 to 2 plain-text sentences (no markdown).\n"
            "2. Do not invent specific listing prices or seller claims.\n"
            "3. End by smoothly returning to the pending choice so they can continue."
        )
        user_prompt = (
            f"Product being shopped for: {product}\n"
            f"Buyer's side question: {user_text}\n"
            f"Pending question to resume after answering: {pending_q_text or 'Continue narrowing down preferences'}\n"
        )
        ctx_block = cls.format_context_block(advisory_slice)
        if ctx_block:
            user_prompt += f"{ctx_block}\n"

        speech: Optional[str] = None
        llm_resp = await llm_gateway.generate(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            tier=LLMTaskTier.REASONING,
            temperature=0.3,
            max_tokens=160,
            caller="orchestrator:interruption",
        )
        if llm_resp and llm_resp.text:
            clean = re.sub(r"[\*#_`]", "", llm_resp.text).strip()
            if len(clean) >= 15:
                speech = clean

        if not speech:
            # Deterministic safe fallback if LLM is unreachable
            if pending_q_text:
                speech = (
                    f"Good question about {product} — both options have their own trade-offs depending on how you plan to use it. "
                    f"Coming back to your selection: {pending_q_text}"
                )
            else:
                speech = f"Good question about {product} — let me know which option sounds closer to what you need, and I'll find the best matches."

        return {
            "action": "interview",
            "query": user_text,
            "speech_response": speech,
            "suggested_chips": suggested_chips,
            "consultation_mode": "ADVISORY_INTERRUPTION",
            "status": "awaiting_interview_response",
            "raw_query": user_text,
            "items": [],
            "verified_count": 0,
            "constraints": active_state,
            "pending_slot": active_state.get("pending_slot"),
            "pending_question": active_state.get("pending_question"),
            "interruption_handled": True,
        }


    # ------------------------------------------------------------------
    # 3. Conversational Action Classification & Buying Advisor Handlers
    # ------------------------------------------------------------------
    @classmethod
    def classify_conversational_action(
        cls,
        user_text: str,
        active_state: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Classify user turn into BUYING_ADVICE | COMPARE | PURCHASE | SEARCH | INTERVIEW.

        Zero-hardcoding: driven purely by universal conversational intent semantics
        and active task state.
        """
        cleaned = str(user_text or "").strip()
        if not cleaned:
            return "INTERVIEW"
        st = active_state if isinstance(active_state, dict) else {}

        # 1. Explicit purchase of a displayed/selected item
        if _PURCHASE_INTENT_RE.search(cleaned):
            return "PURCHASE"

        # 2. Buying advice (best model/specs, "is 8GB RAM good?", trade-off guidance)
        # Takes priority over raw search when user explicitly asks for model/spec advice
        if _BUYING_ADVICE_RE.search(cleaned) and not _EXPLICIT_SEARCH_RE.search(cleaned):
            return "BUYING_ADVICE"

        # 3. Compare / "Find something better" against existing results
        if _COMPARE_OR_BETTER_RE.search(cleaned):
            return "COMPARE"

        # 4. Explicit marketplace search request ("Find available options", "show me listings")
        if _EXPLICIT_SEARCH_RE.search(cleaned):
            return "SEARCH"

        # 5. Mid-interview side question
        if cls.is_mid_interview_interruption(cleaned, st):
            return "BUYING_ADVICE"

        return "INTERVIEW"

    @classmethod
    async def handle_buying_advice(
        cls,
        user_text: str,
        active_state: Dict[str, Any],
        parsed_constraints: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Provide conversational buying advice (recommended models, specs, trade-offs)
        before demanding filters or triggering rigid validation failures.

        Updates hard budget constraints cleanly (price_max, NEVER aspect_filters['Budget'])
        and distinguishes general product knowledge from verified live eBay listing facts.
        """
        from artemis.ai.constraint_parser import constraint_parser

        st = active_state if isinstance(active_state, dict) else {}
        pc = parsed_constraints if isinstance(parsed_constraints, dict) else constraint_parser._deterministic_fallback(user_text)

        # Cleanly apply budget as a hard price ceiling (NEVER as an aspect filter)
        if pc.get("price_max") is not None:
            st["price_max"] = float(pc["price_max"])
            if pc.get("currency"):
                st["currency"] = pc["currency"]
        if pc.get("price_min") is not None:
            st["price_min"] = float(pc["price_min"])
        if isinstance(st.get("aspect_filters"), dict):
            for meta_k in ("Budget", "budget", "Price", "price", "price_max", "max_price"):
                st["aspect_filters"].pop(meta_k, None)

        advisory_slice = cls.slice_for_advisory(st.get("llm_context"), st)
        product = str(
            st.get("product")
            or st.get("search_query")
            or st.get("product_category")
            or pc.get("search_query")
            or "this product"
        ).strip()
        budget_max = st.get("price_max")
        currency = str(st.get("currency") or "USD").upper()
        displayed_items = st.get("items") or []
        selected_item = st.get("active_selected_item") or (displayed_items[0] if displayed_items else None)

        # Build compact factual context from any displayed/selected eBay listings
        listing_context_lines: List[str] = []
        if isinstance(selected_item, dict) and selected_item.get("title"):
            p_val = (selected_item.get("price") or {}).get("value") if isinstance(selected_item.get("price"), dict) else selected_item.get("price")
            listing_context_lines.append(
                f"Currently referenced listing: '{selected_item.get('title')}' (Price: {p_val or 'unknown'}, Condition: {selected_item.get('condition') or 'unconfirmed'})"
            )
        elif displayed_items:
            for idx, it in enumerate(displayed_items[:3], 1):
                if isinstance(it, dict) and it.get("title"):
                    p_val = (it.get("price") or {}).get("value") if isinstance(it.get("price"), dict) else it.get("price")
                    listing_context_lines.append(f"Displayed Option {idx}: '{it.get('title')}' (Price: {p_val or 'unknown'})")

        system_prompt = (
            f"{BUYING_ADVISOR_POLICY}\n\n"
            "Task: Give concise, genuinely helpful buying advice for the user's question.\n"
            "- Recommend the strongest realistic target model(s) and key specifications to look for within their budget.\n"
            "- Clearly note hard constraints (like maximum budget) vs soft preferences (like preferred specs) and what to verify on live listings (condition, seller rating, complete working unit vs parts-only).\n"
            "- Keep it conversational, 3 to 5 sentences, plain text only, and end by offering to search live eBay listings for verified options."
        )
        user_prompt = (
            f"Active Product: {product}\n"
            f"Hard Budget Ceiling: {f'{budget_max} {currency}' if budget_max else 'Not specified yet'}\n"
            f"User Question: {user_text}\n"
        )
        if listing_context_lines:
            user_prompt += "Live Listing Context:\n" + "\n".join(listing_context_lines) + "\n"
        ctx_block = cls.format_context_block(advisory_slice)
        if ctx_block:
            user_prompt += f"{ctx_block}\n"

        speech: Optional[str] = None
        llm_resp = await llm_gateway.generate(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            tier=LLMTaskTier.REASONING,
            temperature=0.35,
            max_tokens=280,
            caller="orchestrator:buying_advice",
        )
        if llm_resp and llm_resp.text:
            clean = re.sub(r"[\*#_`]", "", llm_resp.text).strip()
            if len(clean) >= 20:
                speech = clean

        if not speech:
            budget_phrase = f" within your {int(budget_max) if float(budget_max).is_integer() else budget_max} {currency} maximum budget" if budget_max else ""
            speech = (
                f"For a {product}{budget_phrase}, I recommend focusing on complete, working listings in good or refurbished condition "
                f"with balanced core specifications and a reputable seller, rather than parts-only or incomplete units. "
                f"Would you like me to search live eBay listings now so we can compare the best verified options?"
            )

        chips = ["Find best available options", "Compare alternatives", "Adjust budget"]
        return {
            "action": "buying_advice",
            "query": user_text,
            "speech_response": speech,
            "suggested_chips": chips,
            "consultation_mode": "BUYING_ADVICE",
            "status": "advisory_guidance_provided",
            "raw_query": user_text,
            "items": displayed_items,
            "verified_count": len(displayed_items),
            "constraints": st,
            "hard_constraints": {"price_max": budget_max, "currency": currency} if budget_max else {},
            "advice_provided": True,
        }

    @classmethod
    def _extract_item_summary(cls, item: Dict[str, Any]) -> Dict[str, Any]:
        """Extract strictly verified facts from a marketplace listing without inventing attributes."""
        title = str(item.get("title") or "Untitled listing").strip()
        raw_price = item.get("price")
        if isinstance(raw_price, dict):
            val = raw_price.get("value")
            curr = str(raw_price.get("currency") or "USD").upper()
            price_str = f"{curr} {val}" if val is not None else "price unconfirmed"
            try:
                price_num = float(val) if val is not None else None
            except (TypeError, ValueError):
                price_num = None
        elif raw_price is not None:
            price_str = str(raw_price)
            try:
                price_num = float(raw_price)
            except (TypeError, ValueError):
                price_num = None
        else:
            price_str = "price unconfirmed"
            price_num = None

        cond = str(item.get("condition") or "").strip() or "condition unconfirmed"
        seller = item.get("seller") if isinstance(item.get("seller"), dict) else {}
        seller_pct = seller.get("feedbackPercentage")
        seller_score = seller.get("feedbackScore")
        seller_str = (
            f"{seller_pct}% positive ({seller_score} reviews)"
            if seller_pct is not None and seller_score is not None
            else (f"{seller_pct}% positive" if seller_pct is not None else "seller rating unconfirmed")
        )
        unverified = list(item.get("unverified_constraints") or [])
        return {
            "itemId": item.get("itemId"),
            "title": title,
            "price_str": price_str,
            "price_num": price_num,
            "condition": cond,
            "seller_str": seller_str,
            "itemWebUrl": item.get("itemWebUrl") or item.get("url") or "",
            "unverified": unverified,
        }

    @classmethod
    async def handle_compare_or_better(
        cls,
        user_text: str,
        active_state: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Compare existing top listings (up to 3) using verified marketplace facts first.
        Sets needs_new_search=True only when fewer than 2 cached options exist.
        """
        st = active_state if isinstance(active_state, dict) else {}
        items = [it for it in (st.get("items") or []) if isinstance(it, dict) and it.get("title")]
        if len(items) < 2:
            return {
                "action": "compare",
                "query": user_text,
                "speech_response": "I need at least two verified listings to compare. Let me search eBay for more options within your budget.",
                "suggested_chips": ["Find best available options"],
                "consultation_mode": "PRODUCT_COMPARISON",
                "status": "needs_new_search",
                "needs_new_search": True,
                "compared_items": items,
                "items": items,
                "verified_count": len(items),
                "constraints": st,
            }

        top3 = items[:3]
        summaries = [cls._extract_item_summary(it) for it in top3]
        facts_block = "\n".join(
            f"Option {idx}: {s['title']} | Price: {s['price_str']} | Condition: {s['condition']} | Seller: {s['seller_str']}"
            + (f" | Unverified: {', '.join(s['unverified'])}" if s["unverified"] else "")
            for idx, s in enumerate(summaries, 1)
        )

        system_prompt = (
            f"{BUYING_ADVISOR_POLICY}\n\n"
            "Task: Compare these verified eBay listings concisely (3 to 5 sentences, plain text only).\n"
            "- Highlight the strongest overall pick, best value option, and key trade-offs (price, condition, seller rating).\n"
            "- Only cite facts present in the listing data; disclose any unverified attributes honestly.\n"
            "- End by asking which option the buyer wants to inspect or open."
        )
        user_prompt = f"User Request: {user_text}\nVerified Listings:\n{facts_block}\n"

        speech: Optional[str] = None
        llm_resp = await llm_gateway.generate(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            tier=LLMTaskTier.REASONING,
            temperature=0.3,
            max_tokens=260,
            caller="orchestrator:compare",
        )
        if llm_resp and llm_resp.text:
            clean = re.sub(r"[\*#_`]", "", llm_resp.text).strip()
            if len(clean) >= 20:
                speech = clean

        if not speech:
            parts = [
                f"Option {idx}: {s['title'][:65]} at {s['price_str']} ({s['condition']}, {s['seller_str']})"
                for idx, s in enumerate(summaries, 1)
            ]
            speech = (
                "Here is how the top available options compare based on verified listing details: "
                + "; ".join(parts)
                + ". Any details not listed by the seller (such as battery health) remain unconfirmed until you check the listing. "
                "Which option would you like to open or inspect next?"
            )

        return {
            "action": "compare",
            "query": user_text,
            "speech_response": speech,
            "suggested_chips": ["Open option 1", "Open option 2", "Buy the first one", "Search wider"],
            "consultation_mode": "PRODUCT_COMPARISON",
            "status": "comparison_provided",
            "needs_new_search": False,
            "compared_items": top3,
            "items": items,
            "verified_count": len(items),
            "constraints": st,
        }

    @classmethod
    def handle_purchase_confirmation(
        cls,
        user_text: str,
        active_state: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Gated purchase assistance: requires explicit user confirmation and authorized eBay checkout handoff.
        Never claims an order was placed or synced to eBay Cart without a successful authorized transaction.
        """
        st = active_state if isinstance(active_state, dict) else {}
        items = st.get("items") or []

        # Resolve ordinal reference ("first one", "second one", "option 2") when present
        low = str(user_text or "").lower()
        target = None
        if re.search(r"\b(?:first|1st|option\s*1|#1)\b", low) and len(items) >= 1:
            target = items[0]
        elif re.search(r"\b(?:second|2nd|option\s*2|#2)\b", low) and len(items) >= 2:
            target = items[1]
        elif re.search(r"\b(?:third|3rd|option\s*3|#3)\b", low) and len(items) >= 3:
            target = items[2]
        if target is None:
            target = st.get("active_selected_item") or (items[0] if items else None)

        if not isinstance(target, dict) or not target.get("title"):
            speech = (
                "Before I can prepare a purchase handoff, please tell me which verified listing you want to buy, "
                "or let me find the best available options on eBay first."
            )
            return {
                "action": "purchase_confirmation_required",
                "query": user_text,
                "speech_response": speech,
                "suggested_chips": ["Find best available options"],
                "consultation_mode": "PURCHASE_CONFIRMATION",
                "status": "awaiting_item_selection",
                "order_placed": False,
                "checkout_authorized": False,
                "ebay_cart_synced": False,
                "handoff_mode": "ebay_listing_handoff",
                "items": items,
                "verified_count": len(items),
                "constraints": st,
            }

        st["active_selected_item"] = target
        summary = cls._extract_item_summary(target)

        speech = (
            f"I have not placed any order yet, and ARTEMIS does not automatically sync with eBay Cart or process payment. "
            f"You selected '{summary['title'][:90]}' ({summary['price_str']}, {summary['condition']}, {summary['seller_str']}). "
            f"Please confirm if you would like to open this listing on eBay to complete authorized checkout yourself."
        )
        return {
            "action": "purchase_confirmation_required",
            "query": user_text,
            "speech_response": speech,
            "suggested_chips": ["Confirm and open on eBay", "Compare other options", "Cancel"],
            "consultation_mode": "PURCHASE_CONFIRMATION",
            "status": "awaiting_purchase_confirmation",
            "order_placed": False,
            "checkout_authorized": False,
            "ebay_cart_synced": False,
            "handoff_mode": "ebay_listing_handoff",
            "handoff_url": summary["itemWebUrl"],
            "selected_item": target,
            "items": items,
            "verified_count": len(items),
            "constraints": st,
        }


conversational_orchestrator = ConversationalOrchestrator
