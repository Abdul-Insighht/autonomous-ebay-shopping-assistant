"""Pure turn policy and a request-local execution boundary.

No category-specific heuristics, network calls or state mutation belong here.
Interpretation proposes semantics; the policy derives the permitted effects.
"""
from contextvars import ContextVar
from typing import Any

from backend.domain.contracts import (
    Action, AdvisoryMode, Effect, MessageType, Operation, RequestContext,
    TurnDecision, TurnInterpretation,
)


ACTION_EFFECT = {
    Action.SELECT_ITEM: Effect.OPEN_ITEM,
    Action.SELECT_VARIANT: Effect.SELECT_VARIANT,
    Action.SET_QUANTITY: Effect.SET_QUANTITY,
    Action.ADD_TO_CART: Effect.ADD_TO_CART,
    Action.BUY_CHECKOUT: Effect.CHECKOUT,
    Action.ADD_TO_WATCHLIST: Effect.ADD_TO_WATCHLIST,
    Action.OPEN_BUYING_OPTIONS: Effect.OPEN_BUYING_OPTIONS,
    Action.MAKE_OFFER: Effect.MAKE_OFFER,
    Action.HANDLE_DIALOG: Effect.HANDLE_DIALOG,
    Action.VIEW_CART: Effect.NAVIGATE,
    Action.NAVIGATE_PORTAL: Effect.NAVIGATE,
    Action.SCROLL_DOWN: Effect.NAVIGATE,
    Action.SCROLL_UP: Effect.NAVIGATE,
    Action.GO_BACK: Effect.NAVIGATE,
    Action.APPLY_FILTER: Effect.APPLY_FILTERS,
}

READ_OPERATIONS = {
    Operation.ANSWER_DETAIL, Operation.COMPARE, Operation.EXPLAIN_RANKING,
    Operation.ASPECT_INQUIRY, Operation.RESUME_INTENT, Operation.CLOSE_INTENT,
    Operation.CLARIFY, Operation.TRACK_ORDER, Operation.CANCEL_ORDER,
    Operation.RETURN_ORDER,
}

# ContextVar is per async request, not shared session state. Direct routes have
# no inherited decision; their full authorization boundary is Phase 0/9 work.
current_decision: ContextVar[TurnDecision | None] = ContextVar("shopping_turn_decision", default=None)


class TurnPolicy:
    @staticmethod
    def decide(query: str, interpretation: TurnInterpretation, context: RequestContext,
               state: dict[str, Any] | None = None) -> TurnDecision:
        state = state or {}
        op = interpretation.operation
        intent_id = state.get("intent_id")
        active = bool(intent_id or state.get("search_query") or state.get("product_category"))
        requested = tuple(dict.fromkeys(r.action for r in interpretation.requested_actions))
        reason = "INTERPRETATION_ACCEPTED"
        clarification = interpretation.clarification
        needs_search = False
        confirmation = False
        effects = ()

        # The interpreter cannot grant effects by supplying an action name (case-insensitive grounding).
        q_fold = query.casefold()
        grounded = all(r.source_text.casefold() in q_fold for r in interpretation.requested_actions)
        grounded = grounded and all(c.source_text is None or c.source_text.casefold() in q_fold
                                    for c in interpretation.patch.changes)
        if not grounded:
            op, requested = Operation.CLARIFY, ()
            clarification, reason = "Please clarify the action or requirement you want to change.", "UNGROUNDED_INTERPRETATION"
        if op in READ_OPERATIONS:
            requested = ()
        elif op == Operation.NEW_SEARCH:
            # An explicit new intent is the only way to clear shopping context.
            if active and interpretation.topic_relation == "same":
                op = Operation.MODIFY_REQUIREMENTS
            needs_search = True
            if requested and set(requested) != {Action.SELECT_ITEM}:
                op, requested, needs_search = Operation.CLARIFY, (), False
                clarification, reason = "Please separate the product search from the buying action.", "UNSUPPORTED_COMPOUND_EFFECTS"
            elif requested:
                effects = (Effect.PRESENT_RESULTS, Effect.OPEN_ITEM, Effect.NAVIGATE)
            else:
                effects = (Effect.PRESENT_RESULTS, Effect.NAVIGATE)
        elif op in {Operation.MODIFY_REQUIREMENTS, Operation.MORE_RESULTS, Operation.FIND_ALTERNATIVE_SELLERS}:
            requested = ()
            needs_search = active
            effects = (Effect.PRESENT_RESULTS, Effect.NAVIGATE) if active else ()
            if not active:
                op, reason = Operation.CLARIFY, "NO_ACTIVE_INTENT"
                clarification = "What product would you like to look for?"
        elif op == Operation.ANSWER_SLOT:
            requested = ()
            pending = state.get("pending_slot") or state.get("pending_question")
            if not pending:
                op, reason = Operation.CLARIFY, "NO_MATCHED_PENDING_QUESTION"
                clarification = "Which requirement would you like to update?"
            else:
                from backend.conversation.guidance import matches_pending_question
                if ((pending.get("intent_id") and intent_id and pending["intent_id"] != intent_id)
                        or not matches_pending_question(query, pending)):
                    op, reason = Operation.CLARIFY, "PENDING_QUESTION_ANSWER_MISMATCH"
                    clarification = pending.get("text") or "Please answer the current question or skip it."
                else:
                    needs_search = bool(interpretation.changes_discovery or interpretation.pending_slot_answer)
                    effects = (Effect.PRESENT_RESULTS,) if needs_search else ()
        elif op == Operation.RECOMMEND:
            requested = ()
            needs_search = not bool(state.get("items") or state.get("screen_items"))
            if needs_search and active:
                effects = (Effect.PRESENT_RESULTS,)
            elif needs_search and interpretation.product_text:
                op, effects = Operation.NEW_SEARCH, (Effect.PRESENT_RESULTS,)
            elif needs_search:
                op, needs_search, reason = Operation.CLARIFY, False, "NO_RECOMMENDATION_CONTEXT"
                clarification = "What would you like a recommendation for?"
        elif op == Operation.SELECT_EXISTING_LISTING:
            if set(requested) != {Action.SELECT_ITEM}:
                op, requested, reason = Operation.CLARIFY, (), "SELECTION_ONLY"
                clarification = "Which listing would you like to open?"
            else:
                effects = (Effect.OPEN_ITEM,)
        elif op in {Operation.DEVICE_NAVIGATION, Operation.LISTING_ACTION}:
            navigation = {Action.VIEW_CART, Action.NAVIGATE_PORTAL, Action.SCROLL_DOWN, Action.SCROLL_UP, Action.GO_BACK}
            if op == Operation.DEVICE_NAVIGATION and any(a not in navigation for a in requested):
                op, requested, reason = Operation.CLARIFY, (), "NAVIGATION_EFFECT_MISMATCH"
                clarification = "Please clarify the navigation action you want."
            elif not requested:
                op, reason = Operation.CLARIFY, "NO_EXPLICIT_ACTION"
                clarification = "What action would you like me to perform?"
            elif Action.BUY_CHECKOUT in requested or Action.MAKE_OFFER in requested:
                # Never let a model, stale 'yes', or legacy router approve a
                # high-risk action. Durable context-bound confirmation is Phase 9.
                confirmation, reason = True, "EXPLICIT_CONFIRMATION_REQUIRED"
            else:
                effects = tuple(dict.fromkeys(ACTION_EFFECT[a] for a in requested))
        elif op == Operation.CONFIRM_ACTION:
            op, requested, reason = Operation.CLARIFY, (), "CONFIRMATION_CONTEXT_REQUIRED"
            clarification = "Please confirm the exact listing and buying action on your device."

        if op in READ_OPERATIONS:
            needs_search, effects, requested = False, (), ()
        if confirmation:
            effects = ()
        if op == Operation.NEW_SEARCH:
            message = MessageType.NEW_INTENT
        elif op in {Operation.ANSWER_DETAIL, Operation.ASPECT_INQUIRY}:
            message = MessageType.DETAIL_QUERY
        elif op in {Operation.COMPARE, Operation.RECOMMEND, Operation.EXPLAIN_RANKING}:
            message = MessageType.COMPARE_QUERY
        elif op in {Operation.SELECT_EXISTING_LISTING, Operation.LISTING_ACTION, Operation.DEVICE_NAVIGATION}:
            message = MessageType.MOBILE_ACTION
        elif op in {Operation.MODIFY_REQUIREMENTS, Operation.MORE_RESULTS, Operation.FIND_ALTERNATIVE_SELLERS}:
            message = MessageType.MODIFICATION
        else:
            message = MessageType.FOLLOWUP_ANSWER
        patch = interpretation.patch
        curr_ver = state.get("state_version", 1)
        if patch.changes and patch.expected_state_version == 1 and curr_ver > 1:
            patch = patch.model_copy(update={"expected_state_version": curr_ver})
        return TurnDecision(
            context=context, message_type=message, operation=op,
            intent_id=None if op == Operation.NEW_SEARCH else intent_id,
            product_text=interpretation.product_text or state.get("product_category") or state.get("search_query"),
            advisory_mode=interpretation.advisory_mode, requires_search=needs_search,
            requires_confirmation=confirmation, requires_clarification=op == Operation.CLARIFY,
            allowed_effects=effects, actions=requested, clarification=clarification,
            target_references=interpretation.target_references,
            requested_dimensions=interpretation.requested_dimensions,
            patch=patch, search_text=interpretation.search_text, reason_code=reason,
        )


def legacy_metadata(decision: TurnDecision) -> dict[str, Any]:
    """Compatibility output, derived from a decision rather than reclassified."""
    kind = decision.message_type.value
    if decision.operation in {Operation.RESUME_INTENT, Operation.ASPECT_INQUIRY,
                              Operation.TRACK_ORDER, Operation.CANCEL_ORDER, Operation.RETURN_ORDER}:
        kind = decision.operation.value
    return {"message_type": kind, "target_intent_id": decision.intent_id,
            "detected_product": decision.product_text,
            "is_topic_shift": decision.operation == Operation.NEW_SEARCH,
            "reason": decision.reason_code, "decision": decision.model_dump(mode="json")}


def legacy_plan(decision: TurnDecision, query: str, state: dict[str, Any]):
    from artemis.memory.multi_turn_merger import MultiTurnMerger, ParsedActionPlan
    actions = [action.value for action in decision.actions]
    if decision.requires_search:
        actions.insert(0, "SEARCH")
    if decision.operation == Operation.EXPLAIN_RANKING:
        actions = ["EXPLAIN_MATCHES"]
    # Preserve explicit variation operands across compound buying requests.
    # This does NOT authorize checkout: TurnPolicy and the manual barrier remain.
    variant = MultiTurnMerger.extract_variant(query, state) if "SELECT_VARIANT" in actions else None
    quantity = MultiTurnMerger.extract_quantity(query) if any(a in decision.actions for a in (
        Action.SET_QUANTITY, Action.ADD_TO_CART, Action.BUY_CHECKOUT)) else None
    target = None
    if Action.SELECT_ITEM in decision.actions:
        index = MultiTurnMerger.extract_target_index(query)
        if index is not None:
            target = {"target_index": index}
    return ParsedActionPlan(
        decision.search_text or query, actions, variant=variant, quantity=quantity,
        target_item=target, is_compound=len(actions) > 1,
        intent=decision.operation.value,
        all_variants=MultiTurnMerger.extract_all_variants(query, state) if variant else {},
    )


def require_device_effect(effect: Effect | None = None) -> None:
    """Defense in depth: a read-only shopping turn cannot dispatch gestures."""
    decision = current_decision.get()
    if decision is not None and (not decision.allowed_effects or (effect is not None and effect not in decision.allowed_effects)):
        raise PermissionError("TURN_EFFECT_DENIED: " + decision.operation.value)
