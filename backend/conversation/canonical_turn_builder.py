"""Single Canonical Turn Builder (P1-A Foundation).

Produces a single, immutable CanonicalTurn alongside its underlying
TurnInterpretation, TurnDecision, and TaskResolution so downstream stages
consume one authoritative turn representation without re-parsing the raw query.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from uuid import uuid4

from backend.conversation.interpreter import interpret_local, interpret_turn
from backend.conversation.multilingual import MultilingualAnalysis, analyze_multilingual_turn
from backend.conversation.policy import TurnPolicy
from backend.conversation.task_resolver import TaskResolution, TaskResolutionAction, TaskResolver
from backend.domain.contracts import (
    CanonicalCategory,
    CanonicalProductIdentity,
    CanonicalTurn,
    Effect,
    MessageType,
    MissingInfoItem,
    Operation,
    RequestContext,
    Requirement,
    SourceSpan,
    SufficiencyState,
    TurnDecision,
    TurnInterpretation,
)


@dataclass
class CanonicalTurnBundle:
    canonical_turn: CanonicalTurn
    interpretation: TurnInterpretation
    decision: TurnDecision
    task_resolution: TaskResolution
    multilingual: MultilingualAnalysis


def _derive_category_tier(cat_id: Optional[str], task_resolution: TaskResolution) -> str:
    if task_resolution.ambiguous_candidates:
        return "MEDIUM"
    if cat_id and not str(cat_id).startswith("cat:") and str(cat_id).isdigit():
        return "HIGH"
    return "UNRESOLVED"


def _derive_product_identity(
    raw_message: str,
    interpretation: TurnInterpretation,
    task_resolution: TaskResolution,
    active_state: Dict[str, Any],
) -> Optional[CanonicalProductIdentity]:
    tf_prod = interpretation.turn_frame.product if interpretation.turn_frame else None
    is_new_task = task_resolution.action == TaskResolutionAction.CREATE_TASK
    if is_new_task:
        # Strict task isolation: NEVER inherit previous task's brand or model on CREATE_TASK
        brand = (tf_prod.brand if tf_prod else None) or (task_resolution.extracted_requirements or {}).get("brand")
    else:
        brand = (tf_prod.brand if tf_prod else None) or (task_resolution.extracted_requirements or {}).get("brand") or active_state.get("brand")
    if isinstance(brand, list):
        brand = brand[0] if brand else None
    model = tf_prod.model if tf_prod else (None if is_new_task else active_state.get("model"))

    if task_resolution.action in {TaskResolutionAction.CREATE_TASK, TaskResolutionAction.RESTORE_TASK}:
        name = task_resolution.product_head or task_resolution.search_query or interpretation.product_text or task_resolution.category_name
    else:
        name = (
            active_state.get("product")
            or active_state.get("search_query")
            or task_resolution.product_head
            or interpretation.product_text
            or task_resolution.search_query
            or task_resolution.category_name
        )

    if not name and not brand and not model:
        return None

    head_noun: Optional[str] = None
    if name:
        obj = TaskResolver._extract_product_objective(str(name), str(name))
        head_noun = obj.get("head_noun") or None

    span: Optional[SourceSpan] = interpretation.product.source_span if interpretation.product else None
    if span is None and name:
        m = re.search(re.escape(str(name)), raw_message, re.IGNORECASE)
        if m:
            span = SourceSpan(start=m.start(), end=m.end())

    return CanonicalProductIdentity(
        name=str(name) if name else None,
        brand=str(brand) if brand else None,
        model=str(model) if model else None,
        variant=(task_resolution.extracted_requirements or {}).get("finish") or (task_resolution.extracted_requirements or {}).get("color"),
        head_noun=head_noun,
        source_span=span,
    )


def _merge_canonical_requirements(
    interpretation: TurnInterpretation,
    task_resolution: TaskResolution,
    raw_message: str,
) -> tuple[Requirement, ...]:
    reqs: List[Requirement] = list(interpretation.requirements or ())
    existing_fields = {r.field.casefold() for r in reqs}

    ext = task_resolution.extracted_requirements or {}
    for key, val in ext.items():
        if key in {"product", "search_query", "intent", "raw_query", "subtype_resolved", "product_subtype"} or val in (None, "", [], {}):
            continue
        norm_k = "price" if key in {"budget", "budget_max", "budget_min"} else key
        if norm_k.casefold() in existing_fields and key != "features":
            continue
        if key == "exclusions" and isinstance(val, list):
            for idx, ex in enumerate(val):
                if not isinstance(ex, dict):
                    continue
                ex_val = ex.get("value")
                if not ex_val:
                    continue
                reqs.append(Requirement(
                    requirement_id=f"req_excl_{idx}_{uuid4().hex[:6]}",
                    field=str(ex.get("field") or "keyword"),
                    operator="neq",
                    value=ex_val,
                    strength="hard",
                    origin="explicit",
                    source_text=str(ex.get("source_text") or raw_message),
                    semantic_role="exclusion",
                ))
            continue
        if key == "features" and isinstance(val, list):
            for idx, feat in enumerate(val):
                reqs.append(Requirement(
                    requirement_id=f"req_feat_{idx}_{uuid4().hex[:6]}",
                    field="feature",
                    operator="eq",
                    value=str(feat),
                    strength="hard",
                    origin="explicit",
                    source_text=raw_message,
                    semantic_role="feature",
                ))
            continue
        op = "lte" if key in {"budget", "budget_max"} else ("gte" if key == "budget_min" else ("in" if isinstance(val, list) else "eq"))
        role = "functional" if norm_k in {"intended_use", "use_case", "functional_requirement"} else ("environmental" if norm_k == "environmental_context" else "attribute")
        try:
            reqs.append(Requirement(
                requirement_id=f"req_{norm_k}_{uuid4().hex[:6]}",
                field=norm_k,
                operator=op,
                value=val,
                strength="hard",
                origin="explicit",
                source_text=raw_message,
                semantic_role=role,
            ))
            existing_fields.add(norm_k.casefold())
        except Exception:
            pass
    return tuple(reqs)


def _reconcile(
    decision: TurnDecision,
    interpretation: TurnInterpretation,
    task_resolution: TaskResolution,
    multilingual: MultilingualAnalysis,
    active_state: Dict[str, Any],
) -> tuple[TurnDecision, str]:
    """Reconcile policy decision with resolved task lifecycle in one authoritative step."""
    topic_rel = interpretation.topic_relation

    if task_resolution.action == TaskResolutionAction.CLARIFY:
        dec = decision.model_copy(update={
            "operation": Operation.CLARIFY,
            "requires_clarification": True,
            "requires_search": False,
            "allowed_effects": (),
            "actions": (),
            "clarification": task_resolution.clarification_question or decision.clarification,
            "reason_code": "TASK_RESOLUTION_CLARIFY",
        })
        return dec, topic_rel

    if task_resolution.action == TaskResolutionAction.RESTORE_TASK:
        has_refinement = bool(
            task_resolution.extracted_requirements
            or task_resolution.extracted_budget is not None
            or task_resolution.filter_ast
            or interpretation.patch.changes
            or multilingual.is_refinement_command
        )
        prod_lbl = task_resolution.product_head or task_resolution.search_query or task_resolution.category_name or decision.product_text
        if has_refinement:
            restored_intent = (
                getattr(task_resolution, "target_intent_id", None)
                or getattr(task_resolution, "target_task_id", None)
                or decision.intent_id
                or active_state.get("intent_id")
            )
            dec = decision.model_copy(update={
                "message_type": MessageType.MODIFICATION,
                "operation": Operation.MODIFY_REQUIREMENTS,
                "intent_id": restored_intent,
                "product_text": prod_lbl,
                "requires_clarification": False,
                "requires_search": True,
                "allowed_effects": (Effect.PRESENT_RESULTS, Effect.NAVIGATE),
                "actions": (),
                "reason_code": "RESTORE_TASK_AND_REFINE",
            })
        else:
            dec = decision.model_copy(update={
                "message_type": MessageType.RESUME_INTENT,
                "operation": Operation.RESUME_INTENT,
                "product_text": task_resolution.category_name or prod_lbl,
                "requires_clarification": False,
                "requires_search": False,
                "allowed_effects": (),
                "actions": (),
                "reason_code": "RESTORE_TASK",
            })
        return dec, "restore"

    if task_resolution.action == TaskResolutionAction.CREATE_TASK:
        # Never bypass TurnPolicy safety/grounding rejections
        _policy_blocked = decision.reason_code in {
            "UNGROUNDED_INTERPRETATION",
            "UNSUPPORTED_COMPOUND_EFFECTS",
            "EXPLICIT_CONFIRMATION_REQUIRED",
        }
        if not _policy_blocked and decision.operation not in {Operation.LISTING_ACTION, Operation.DEVICE_NAVIGATION, Operation.ANSWER_DETAIL}:
            prod_lbl = task_resolution.product_head or task_resolution.search_query or task_resolution.category_name or decision.product_text
            dec = decision.model_copy(update={
                "message_type": MessageType.NEW_INTENT,
                "operation": Operation.NEW_SEARCH,
                "intent_id": None,
                "product_text": prod_lbl,
                "requires_clarification": False,
                "requires_search": True,
                "allowed_effects": (Effect.PRESENT_RESULTS, Effect.NAVIGATE),
                "reason_code": "CREATE_TASK_NEW_SEARCH",
            })
            return dec, "new"

    if task_resolution.action in {TaskResolutionAction.CONTINUE_TASK, TaskResolutionAction.UPDATE_INTENT}:
        if decision.operation == Operation.NEW_SEARCH and multilingual.is_refinement_command:
            dec = decision.model_copy(update={
                "message_type": MessageType.MODIFICATION,
                "operation": Operation.MODIFY_REQUIREMENTS,
                "requires_clarification": False,
                "requires_search": True,
                "allowed_effects": (Effect.PRESENT_RESULTS, Effect.NAVIGATE),
                "reason_code": "CONTINUE_TASK_REFINEMENT",
            })
            return dec, "same"
        return decision, "same"

    return decision, topic_rel


class CanonicalTurnBuilder:
    """Single central builder for CanonicalTurn and coordinated routing outputs."""

    @classmethod
    def _assemble(
        cls,
        *,
        raw_message: str,
        buyer_id: Optional[str],
        session_id: Optional[str],
        device_id: Optional[str],
        conversation_id: Optional[str],
        active_state: Dict[str, Any],
        active_task: Optional[Dict[str, Any]],
        existing_tasks: List[Dict[str, Any]],
        interpretation: TurnInterpretation,
        multilingual: MultilingualAnalysis,
    ) -> CanonicalTurnBundle:
        task_resolution = TaskResolver.resolve(
            raw_message,
            active_task,
            existing_tasks,
            interpretation=interpretation,
        )

        # Build policy_state carefully without mutating active_state
        policy_state = dict(active_state)
        if task_resolution.action == TaskResolutionAction.RESTORE_TASK and task_resolution.target_task_id:
            policy_state.setdefault("product_category", task_resolution.category_name)
            policy_state.setdefault("search_query", task_resolution.search_query)

        ctx = RequestContext(
            user_id=buyer_id,
            session_id=session_id,
            device_id=device_id,
        )
        raw_decision = TurnPolicy.decide(raw_message, interpretation, ctx, policy_state)
        decision, resolved_topic_rel = _reconcile(
            raw_decision, interpretation, task_resolution, multilingual, policy_state
        )

        is_new_task = task_resolution.action == TaskResolutionAction.CREATE_TASK
        if is_new_task:
            # Strict task isolation: NEVER inherit previous task's category ID, name, or path on CREATE_TASK
            cat_id = task_resolution.category_id
            cat_name = task_resolution.category_name
            cat_path: Tuple[str, ...] = ()
        else:
            cat_id = task_resolution.category_id or active_state.get("category_id")
            cat_name = task_resolution.category_name or active_state.get("product_category")
            cat_path = tuple(active_state.get("category_path") or ())
        cat_tier = _derive_category_tier(cat_id, task_resolution)
        category = CanonicalCategory(
            id=str(cat_id) if cat_id else None,
            name=str(cat_name) if cat_name else None,
            path=cat_path,
            tier=cat_tier,
            source="task_resolver" if task_resolution.category_id else None,
        )

        product_identity = _derive_product_identity(raw_message, interpretation, task_resolution, active_state)
        requirements = _merge_canonical_requirements(interpretation, task_resolution, raw_message)

        prefs: Dict[str, Any] = {}
        if task_resolution.intended_use:
            prefs["intended_use"] = task_resolution.intended_use
        if task_resolution.environmental_context:
            prefs["environmental_context"] = task_resolution.environmental_context
        if task_resolution.functional_requirement:
            prefs["functional_requirement"] = task_resolution.functional_requirement

        refs = tuple(dict.fromkeys(list(decision.target_references or ()) + (["previous_task"] if multilingual.refers_to_previous_task else [])))

        missing: List[MissingInfoItem] = []
        if decision.requires_clarification:
            missing.append(MissingInfoItem(
                field="product_identity" if not product_identity else "task_target",
                severity="IDENTITY_CRITICAL",
                reason=decision.clarification or "Ambiguous request requires clarification",
            ))

        if decision.requires_clarification:
            search_suff = SufficiencyState.BLOCKED
        elif decision.requires_search:
            search_suff = SufficiencyState.READY
        else:
            search_suff = SufficiencyState.PENDING

        canonical_turn = CanonicalTurn(
            turn_id=ctx.turn_id,
            buyer_id=buyer_id,
            session_id=session_id,
            device_id=device_id,
            conversation_id=conversation_id,
            task_id=task_resolution.target_task_id or (active_task.get("id") if active_task else None),
            intent_id=decision.intent_id or active_state.get("intent_id"),
            raw_message=raw_message,
            detected_language=multilingual.language,
            operation=decision.operation,
            message_type=decision.message_type,
            topic_relation=resolved_topic_rel,
            product_identity=product_identity,
            category=category,
            requirements=requirements,
            preferences=prefs,
            references=refs,
            missing_information=tuple(missing),
            search_sufficiency=search_suff,
            recommendation_sufficiency=SufficiencyState.PENDING,
            patch=decision.patch,
            interpretation_source=interpretation.source,
            advisory_mode=decision.advisory_mode,
            requires_search=decision.requires_search,
            requires_clarification=decision.requires_clarification,
            requires_confirmation=decision.requires_confirmation,
            clarification=decision.clarification,
            search_text=task_resolution.search_query or decision.search_text or (product_identity.name if product_identity else None),
            requested_actions=interpretation.requested_actions,
        )
        return CanonicalTurnBundle(
            canonical_turn=canonical_turn,
            interpretation=interpretation,
            decision=decision,
            task_resolution=task_resolution,
            multilingual=multilingual,
        )

    @classmethod
    def _build_policy_state(
        cls,
        active_state: Dict[str, Any],
        active_task: Optional[Dict[str, Any]],
        existing_tasks: List[Dict[str, Any]],
        active_intent: Optional[Dict[str, Any]] = None,
        pending_slot: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        policy_state = dict(active_intent or {})
        policy_state.update(active_state or {})
        if pending_slot is not None:
            policy_state["pending_slot"] = pending_slot
        policy_state["items"] = active_state.get("items") or active_state.get("screen_items") or []
        paused = [
            {
                "id": t.get("id"),
                "category": t.get("resolved_category_name") or t.get("category_name") or t.get("search_query"),
                "search_query": t.get("search_query"),
                "status": t.get("status"),
            }
            for t in (existing_tasks or [])
            if not active_task or t.get("id") != active_task.get("id")
        ]
        policy_state["paused_tasks"] = paused
        return policy_state

    @classmethod
    async def build_async(
        cls,
        *,
        raw_message: str,
        buyer_id: Optional[str] = None,
        session_id: Optional[str] = None,
        device_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        active_state: Optional[Dict[str, Any]] = None,
        active_task: Optional[Dict[str, Any]] = None,
        existing_tasks: Optional[List[Dict[str, Any]]] = None,
        active_intent: Optional[Dict[str, Any]] = None,
        pending_slot: Optional[Dict[str, Any]] = None,
    ) -> CanonicalTurnBundle:
        st = dict(active_state or {})
        tasks = list(existing_tasks or [])
        ml = analyze_multilingual_turn(
            raw_message,
            has_active_task=bool(active_task or st.get("intent_id") or st.get("search_query")),
            has_paused_tasks=any(not active_task or t.get("id") != active_task.get("id") for t in tasks),
        )
        policy_state = cls._build_policy_state(st, active_task, tasks, active_intent, pending_slot)
        interpretation = await interpret_turn(raw_message, policy_state)
        return cls._assemble(
            raw_message=raw_message,
            buyer_id=buyer_id,
            session_id=session_id,
            device_id=device_id,
            conversation_id=conversation_id,
            active_state=st,
            active_task=active_task,
            existing_tasks=tasks,
            interpretation=interpretation,
            multilingual=ml,
        )

    @classmethod
    def build_sync(
        cls,
        *,
        raw_message: str,
        buyer_id: Optional[str] = None,
        session_id: Optional[str] = None,
        device_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        active_state: Optional[Dict[str, Any]] = None,
        active_task: Optional[Dict[str, Any]] = None,
        existing_tasks: Optional[List[Dict[str, Any]]] = None,
        active_intent: Optional[Dict[str, Any]] = None,
        pending_slot: Optional[Dict[str, Any]] = None,
    ) -> CanonicalTurnBundle:
        st = dict(active_state or {})
        tasks = list(existing_tasks or [])
        ml = analyze_multilingual_turn(
            raw_message,
            has_active_task=bool(active_task or st.get("intent_id") or st.get("search_query")),
            has_paused_tasks=any(not active_task or t.get("id") != active_task.get("id") for t in tasks),
        )
        policy_state = cls._build_policy_state(st, active_task, tasks, active_intent, pending_slot)
        interpretation = interpret_local(raw_message, policy_state)
        return cls._assemble(
            raw_message=raw_message,
            buyer_id=buyer_id,
            session_id=session_id,
            device_id=device_id,
            conversation_id=conversation_id,
            active_state=st,
            active_task=active_task,
            existing_tasks=tasks,
            interpretation=interpretation,
            multilingual=ml,
        )
