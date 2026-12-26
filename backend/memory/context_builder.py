"""Bounded context assembly for the LLM Shopping Advisor (Blueprint section 6).

Builds the context payload sent to the LLM from persistent/user/task/product
sources, enforcing the raw-API-payload policy (normalized summaries only) and
configurable token/size budgets.

The context is assembled from layers:
- current user message
- active shopping task state
- relevant long-term user preferences
- rolling conversation summary
- recent relevant messages
- selected product summaries
- search evidence
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

DEFAULT_TOKEN_BUDGET = 3500
MAX_RECENT_MESSAGES = 8
MAX_SELECTED_PRODUCTS = 5
MAX_SUMMARY_CHARS = 2200
MAX_SEARCH_EVIDENCE_CHARS = 1500


class ShoppingContext:
    """Assembled, bounded context for a single shopping turn."""

    def __init__(
        self,
        current_message: str = "",
        task_state: Optional[Dict[str, Any]] = None,
        preferences: Optional[List[Dict[str, Any]]] = None,
        summary: Optional[str] = None,
        summary_task_id: Optional[str] = None,
        recent_messages: Optional[List[Dict[str, Any]]] = None,
        selected_products: Optional[List[Dict[str, Any]]] = None,
        search_evidence: Optional[Dict[str, Any]] = None,
        token_budget: int = DEFAULT_TOKEN_BUDGET,
    ) -> None:
        self.current_message = current_message
        self.task_state = task_state or {}
        self.preferences = list(preferences or [])
        self.summary = summary or ""
        self.summary_task_id = summary_task_id
        self.recent_messages = list(recent_messages or [])
        self.selected_products = list(selected_products or [])
        self.search_evidence = search_evidence or {}
        self.token_budget = token_budget

    def to_dict(self) -> Dict[str, Any]:
        return {
            "active_task_id": (self.task_state or {}).get("task_id") or (self.task_state or {}).get("id"),
            "current_message": self.current_message,
            "task_state": self.task_state,
            "preferences": self.preferences,
            "summary": self.summary,
            "summary_task_id": self.summary_task_id,
            "recent_messages": self.recent_messages,
            "selected_products": self.selected_products,
            "search_evidence": self.search_evidence,
            "token_budget": self.token_budget,
        }


def _truncate(value: Any, max_chars: int) -> str:
    text = str(value or "")
    if len(text) <= max_chars:
        return text
    return text[:max_chars]


def _bound_payload(value: Any, max_chars: int) -> Any:
    """Keep structured evidence structured while enforcing a size budget.

    The context payload is consumed as a mapping by downstream code, so an
    oversized object is replaced with a bounded mapping instead of being
    silently coerced into a string.
    """
    if not value:
        return value
    try:
        text = json.dumps(value, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = str(value)
    if len(text) <= max_chars:
        return value
    return {"truncated": True, "preview": text[:max_chars]}


def build_context(
    current_message: str = "",
    task_state: Optional[Dict[str, Any]] = None,
    preferences: Optional[List[Dict[str, Any]]] = None,
    summary: Optional[str] = None,
    summary_task_id: Optional[str] = None,
    recent_messages: Optional[List[Dict[str, Any]]] = None,
    selected_products: Optional[List[Dict[str, Any]]] = None,
    search_evidence: Optional[Dict[str, Any]] = None,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
) -> ShoppingContext:
    """Assembles a bounded shopping context from its source layers."""
    ctx = ShoppingContext(
        current_message=current_message,
        task_state=task_state or {},
        preferences=list(preferences or []),
        summary=summary or "",
        summary_task_id=summary_task_id,
        recent_messages=list(recent_messages or []),
        selected_products=list(selected_products or []),
        search_evidence=search_evidence or {},
        token_budget=token_budget,
    )
    ctx.recent_messages = ctx.recent_messages[-MAX_RECENT_MESSAGES:]
    ctx.selected_products = ctx.selected_products[:MAX_SELECTED_PRODUCTS]
    ctx.summary = _truncate(ctx.summary, MAX_SUMMARY_CHARS)
    if ctx.search_evidence:
        ctx.search_evidence = _bound_payload(
            ctx.search_evidence, MAX_SEARCH_EVIDENCE_CHARS
        )
    return ctx


def context_payload(ctx: ShoppingContext) -> Dict[str, Any]:
    """Serializes the context, applying text budgets before returning to the LLM layer."""
    return {
        "current_message": ctx.current_message,
        "task_state": ctx.task_state,
        "preferences": [p.to_dict() if hasattr(p, "to_dict") else p for p in ctx.preferences],
        "summary": _truncate(ctx.summary, MAX_SUMMARY_CHARS),
        "recent_messages": [
            {
                "role": m.get("role") or m.get("author") or "user",
                "content": _truncate(m.get("content") or m.get("text") or "", 1200),
            }
            for m in ctx.recent_messages
        ],
        "selected_products": [
            {
                "item_id": p.get("item_id") or p.get("ebay_item_id") or p.get("listing_id"),
                "title": p.get("title"),
                "price": p.get("price") or p.get("base_price"),
                "currency": p.get("currency"),
                "condition": p.get("condition"),
                "seller": p.get("seller"),
                "category_id": p.get("category_id"),
            }
            for p in ctx.selected_products
            if isinstance(p, dict)
        ][:MAX_SELECTED_PRODUCTS],
        "search_evidence": ctx.search_evidence,
        "token_budget": ctx.token_budget,
    }


class ContextBuilder:
    """Retrieve only the relevant layers for one LLM turn.

    This is the service the blueprint describes in section 6: it pulls bounded
    conversation, task, preference and product context from the persistent
    store instead of sending the whole database or raw API payloads to the LLM.
    """

    def __init__(self, store=None) -> None:
        self._store = store

    @property
    def store(self):
        if self._store is None:
            from backend.memory.store import get_store

            self._store = get_store()
        return self._store

    def build(
        self,
        user_id: str,
        conversation_id: str,
        task_id: Optional[str] = None,
        current_message: str = "",
        token_budget: int = DEFAULT_TOKEN_BUDGET,
        relevant_preference_keys: Optional[List[str]] = None,
    ) -> ShoppingContext:
        from contextlib import nullcontext
        from backend.memory.normalization import product_summary
        from backend.memory.user_preferences import UserPreference

        _tx = self.store.transaction() if hasattr(self.store, "transaction") else nullcontext()
        with _tx:
            conversation = self.store.get_conversation(conversation_id)
            active_task_id = task_id or (conversation or {}).get("active_task_id")
            task_state = self.store.task_state(active_task_id) if active_task_id else {}
            if active_task_id:
                task = self.store.get_task(active_task_id)
                if not task or task.get("conversation_id") != conversation_id:
                    raise ValueError("Context task does not belong to this conversation")
                # Unify canonical task_state: always expose both requirements mapping and constraints list
                if isinstance(task_state, dict) and "requirements" not in task_state:
                    _req_map = {
                        c["requirement_key"]: c.get("value")
                        for c in (task_state.get("constraints") or [])
                        if isinstance(c, dict) and c.get("requirement_key")
                    }
                    task_state = {**task_state, "requirements": _req_map}

            # Callers may pass either the blueprint user ID or the device/session
            # identity used by the legacy pipeline. Resolve both to one owner.
            resolved_user_id = user_id
            if user_id:
                try:
                    resolved_user_id = self.store.get_or_create_user(str(user_id))["id"]
                except Exception:
                    resolved_user_id = user_id
            preference_rows = (
                self.store.get_relevant_preferences(
                    resolved_user_id, category=(task_state.get("category") or {}).get("name"),
                    relevant_keys=relevant_preference_keys
                )
                if resolved_user_id
                else []
            )
            preferences = [UserPreference.from_dict(row) for row in preference_rows]

            summary_row = self.store.get_latest_summary(conversation_id)
            summary = (summary_row or {}).get("summary_text") or ""

            task_list_unknown = False
            try:
                conv_tasks = self.store.list_tasks(conversation_id) if hasattr(self.store, "list_tasks") else []
            except Exception:
                # Fail-closed: never assume 0 tasks when task-list lookup fails
                conv_tasks = []
                task_list_unknown = True

            if active_task_id:
                recent_messages = self.store.get_relevant_recent_messages(
                    conversation_id=conversation_id,
                    task_id=active_task_id,
                    limit=MAX_RECENT_MESSAGES,
                )
            elif task_list_unknown or len(conv_tasks) > 0:
                # Fail-closed: conversation has tasks (or unknown task count) with no active_task_id
                recent_messages = []
            else:
                recent_messages = self.store.get_relevant_recent_messages(
                    conversation_id=conversation_id,
                    task_id=None,
                    limit=MAX_RECENT_MESSAGES,
                )

            # Strict Cross-Task Summary Isolation (fail-closed):
            # Omit conversation-wide summary whenever task count is unknown, multiple tasks exist,
            # or active_task_id is missing on a conversation that has tasks.
            summary_task_id: Optional[str] = None
            if (
                task_list_unknown
                or len(conv_tasks) > 1
                or (not active_task_id and len(conv_tasks) > 0)
                or (active_task_id and not recent_messages)
            ):
                summary = ""
            else:
                summary = summary[:600]
                if summary and active_task_id:
                    summary_task_id = active_task_id

            selected_rows = (
                self.store.get_selected_products(active_task_id, limit=MAX_SELECTED_PRODUCTS)
                if active_task_id
                else []
            )
            selected_products = [
                {**product_summary(row), "task_id": row.get("task_id") or active_task_id}
                for row in selected_rows
            ]

            evidence = (
                self.store.get_latest_evidence(active_task_id) if active_task_id else {}
            )
            if isinstance(evidence, dict) and evidence and active_task_id:
                evidence = {**evidence, "task_id": active_task_id}

        return build_context(
            current_message=current_message,
            task_state=task_state,
            preferences=preferences,
            summary=summary,
            summary_task_id=summary_task_id,
            recent_messages=recent_messages,
            selected_products=selected_products,
            search_evidence=evidence,
            token_budget=token_budget,
        )
