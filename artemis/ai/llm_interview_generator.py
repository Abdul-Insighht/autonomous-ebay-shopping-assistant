"""
LLM-Driven Dynamic Interview Question Generator.
Implements Mandatory Architectural Requirement: Universal Conversational Intelligence.
Synthesizes natural, context-aware clarification and preference questions using the
configured LLM grounded in eBay Taxonomy aspects, with zero hardcoded category templates.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

import httpx

from artemis.core.config import settings
from artemis.core.logger import get_logger

logger = get_logger("llm_interview_generator")


class LLMInterviewGenerator:
    """Generates dynamic, context-aware shopping interview questions via LLM."""

    # Backoff timestamp if API fails
    _failure_until: float = 0.0

    @classmethod
    async def generate_interview_question(
        cls,
        product: str,
        known_requirements: Dict[str, Any],
        unexplored_aspects: Optional[List[str]] = None,
        active_task_context: Optional[Dict[str, Any]] = None,
        suggested_chips: Optional[List[str]] = None,
        fallback_question: Optional[str] = None,
        search_evidence: Optional[Dict[str, Any]] = None,
        llm_context: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Dynamically synthesizes a natural shopping interview question.
        Grounded in the product, user's stated requirements, unknown category aspects,
        and preliminary catalog search evidence.
        """
        product_clean = (product or "item").strip()
        known = {k: v for k, v in (known_requirements or {}).items() if v not in (None, "", [], {})}
        unexplored = unexplored_aspects or []
        chips = suggested_chips or []
        paused_prods = list((active_task_context or {}).get("paused_products") or [])

        # Fallback question sanitization against cross-task and cross-domain contamination
        clean_fallback = fallback_question
        if clean_fallback:
            low_fb = clean_fallback.lower()
            # Discard fallback question if it mentions any paused product of another task
            for pp in paused_prods:
                if pp and len(pp) >= 3 and pp in low_fb and pp not in product_clean.lower():
                    logger.warning(f"Scrubbed fallback question due to paused product collision '{pp}': {clean_fallback}")
                    clean_fallback = None
                    break

        # If LLM API key (W&B / OpenAI or Gemini) is available and not in backoff, invoke LLM
        now = time.time()
        if (settings.OPENAI_API_KEY or settings.GEMINI_API_KEY) and now >= cls._failure_until:
            try:
                from backend.conversation.orchestrator import BUYING_ADVISOR_POLICY
                system_instruction = (
                    f"{BUYING_ADVISOR_POLICY}\n\n"
                    "OUTPUT FORMAT FOR THIS TURN:\n"
                    "- Output ONLY 1 to 2 concise, warm plain-text sentences ending with a single helpful question.\n"
                    "- Ground any price range or options strictly in the Discovered Marketplace Catalog Evidence below.\n"
                    "- Strictly focus ONLY on the designated 'Product being shopped for' and never repeat already-known attributes."
                )

                ev_lines = []
                if search_evidence:
                    ev_items = search_evidence.get("items") or search_evidence.get("cached_items") or []
                    if ev_items:
                        ev_lines.append(f"{len(ev_items)} candidate listings inspected in DB/catalog")
                        prices = []
                        for it in ev_items:
                            p_obj = it.get("price") if isinstance(it, dict) else None
                            if isinstance(p_obj, dict) and p_obj.get("value") is not None:
                                try:
                                    prices.append(float(p_obj["value"]))
                                except (TypeError, ValueError):
                                    pass
                        if prices:
                            ev_lines.append(f"Observed price range: {min(prices):.0f} to {max(prices):.0f}")
                    p_stats = search_evidence.get("price_stats") or search_evidence.get("price_histogram") or {}
                    if isinstance(p_stats, dict) and p_stats.get("median"):
                        ev_lines.append(
                            f"Price quartiles ({p_stats.get('currency', 'USD')}): "
                            f"min {p_stats.get('min')}, median {p_stats.get('median')}, max {p_stats.get('max')}"
                        )
                    if search_evidence.get("popular_brands"):
                        ev_lines.append(f"Available brands: {', '.join(search_evidence['popular_brands'][:5])}")
                    asp_dist = search_evidence.get("aspect_distributions") or search_evidence.get("aspects") or {}
                    if isinstance(asp_dist, dict) and asp_dist:
                        top_asp_str = []
                        for ak, av in list(asp_dist.items())[:4]:
                            if isinstance(av, dict) and av:
                                top_vals = [str(k) for k in list(av.keys())[:4]]
                                top_asp_str.append(f"{ak}: {', '.join(top_vals)}")
                            elif isinstance(av, list) and av:
                                top_asp_str.append(f"{ak}: {', '.join(str(x) for x in av[:4])}")
                        if top_asp_str:
                            ev_lines.append("Available catalog options -> " + "; ".join(top_asp_str))

                user_prompt = (
                    f"Product being shopped for: '{product_clean}'\n"
                    f"Known user requirements: {json.dumps(known, default=str)}\n"
                    f"Unknown high-priority product aspects to consider: {', '.join(unexplored[:5]) if unexplored else 'the few attributes that most affect suitability'}\n"
                )
                if ev_lines:
                    user_prompt += f"Discovered marketplace catalog evidence: {'; '.join(ev_lines)}\n"
                if chips:
                    user_prompt += f"Suggested options for user: {', '.join(chips[:5])}\n"
                if clean_fallback:
                    user_prompt += f"Current draft question whose intent must be preserved: {clean_fallback}\n"
                if llm_context:
                    from backend.conversation.orchestrator import ConversationalOrchestrator
                    _iv_slice = ConversationalOrchestrator.slice_for_interview(llm_context, active_task_context)
                    _ctx_block = ConversationalOrchestrator.format_context_block(_iv_slice)
                    if _ctx_block:
                        user_prompt += f"{_ctx_block}\n"

                from backend.ai.llm_gateway import LLMTaskTier, llm_gateway
                llm_resp = await llm_gateway.generate(
                    system_prompt=system_instruction,
                    user_prompt=user_prompt,
                    tier=LLMTaskTier.REASONING,
                    temperature=0.4,
                    max_tokens=100,
                    caller="llm_interview_generator",
                )
                if llm_resp and llm_resp.text:
                    clean_text = re.sub(r"[\*#_`]", "", llm_resp.text).strip()
                    if cls._is_valid_generated_question(clean_text, known, product=product_clean, paused_products=paused_prods):
                        logger.info(f"LLM ({llm_resp.provider}/{llm_resp.model}) dynamically generated interview question: '{clean_text}'")
                        return clean_text

            except Exception as e:
                logger.warning(f"LLM interview generation overall error: {e}")
                cls._failure_until = time.time() + 30.0

        # Safe fallback: generic dynamic assembly without hardcoded category templates
        if clean_fallback and not cls._is_hardcoded_anti_pattern(clean_fallback):
            return clean_fallback

        # Category-independent dynamic fallback
        has_known_budget = any(
            known.get(bk) not in (None, "", [], {})
            for bk in ("budget", "price_max", "max_price")
        ) or any("budget" in str(k).lower() for k in known if known.get(k) not in (None, "", [], {}))
        if not has_known_budget:
            return f"What approximate budget do you have in mind for this {product_clean}?"
        if unexplored:
            first_unexp = unexplored[0].replace("_", " ")
            return f"Do you have any preference for the {first_unexp} of your {product_clean}?"
        return f"Could you tell me a bit more about what features or style you prefer for this {product_clean}?"

    @classmethod
    def _is_valid_generated_question(
        cls,
        text: str,
        known: Dict[str, Any],
        product: str = "",
        paused_products: Optional[List[str]] = None,
    ) -> bool:
        """Reject malformed, repetitive, cross-contaminated, or unsafe LLM interview output."""
        if not text:
            return False
        cleaned = text.strip().strip('"').strip()
        if not (12 <= len(cleaned) <= 240):
            return False
        if cleaned.count("?") != 1 or not cleaned.endswith("?"):
            return False
        low = cleaned.lower()
        if re.search(r"[\r\n]|```|\{|\}|<|>", cleaned):
            return False
        # Cross-Task Contamination Guard: Reject question if it mentions any paused product of another task
        for pp in (paused_products or []):
            if pp and len(pp) >= 3 and pp in low and pp not in product.lower():
                logger.warning(f"Rejected generated question due to cross-task contamination of '{pp}': {cleaned}")
                return False
        # Never let a conversational preamble leak into product identity.
        if re.search(r"\bi\s*['\u2019]?\s*m\s+looking\s+for\b", low):
            return False
        # Reject raw supplier packaging/assembly/logistics jargon across all product domains
        if re.search(r"\b(?:ready[- ]to[- ]fly|bind[- ]and[- ]fly|bare[- ]tool\b|diy\s+kit|oem\s+packag\w*|bulk\s+packag\w*)\b", low):
            return False
        # Do not ask for a budget that the user already supplied.
        has_budget = any(known.get(bk) not in (None, "", [], {}) for bk in ("budget", "price_max", "max_price"))
        if ("budget" in low or "$" in cleaned) and has_budget:
            return False
        # Do not re-ask about an attribute slot we already know (but allow mentioning the product/brand in context).
        for key in ("brand", "size", "condition"):
            val = known.get(key)
            if val not in (None, "", [], {}) and re.search(rf"\b(?:which|what|prefer(?:red)?)\s+{key}\b", low):
                return False
        return True

    @classmethod
    def _is_hardcoded_anti_pattern(cls, text: str) -> bool:
        """Reject empty or malformed fallback questions without static category templates."""
        if not text or not isinstance(text, str):
            return True
        cleaned = text.strip()
        return not (len(cleaned) >= 10 and cleaned.endswith("?"))
