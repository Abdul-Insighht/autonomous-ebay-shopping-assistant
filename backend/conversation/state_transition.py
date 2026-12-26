"""Controlled shopping task state transitions and isolation helpers (P1-A)."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any, Dict, Optional, Tuple

from artemis.core.logger import get_logger
from artemis.memory.multi_turn_merger import MultiTurnMerger
from backend.conversation.patches import apply_patch
from backend.domain.contracts import CanonicalTurn, Operation

logger = get_logger("state_transition")

_SESSION_PRESERVED_KEYS = ("session_cart", "session_watchlist", "session_bundle")

_TASK_SCOPED_RESET_KEYS = (
    "items",
    "displayed_items",
    "candidates",
    "screen_items",
    "top_item",
    "active_selected_item",
    "selected_item_id",
    "selected_item_details",
    "is_item_screen_open",
    "display_batch_id",
    "intent_id",
    "pending_slot",
    "pending_question",
    "pending_category",
    "pending_interview_question",
    "interview_stage",
    "interview_ack_speech",
    "interview_needed",
    "category_interview_completed",
    "preference_discovery_completed",
    "preference_discovery_turns",
    "preference_states",
    "preference_answers",
    "known_preferences",
    "prerequisite_completed",
    "category_disambiguation_asked",
    "product_type_clarified",
    "subtype_resolved",
    "product_subtype",
    "aspect_filters",
    "raw_aspects",
    "requirements",
    "requested_requirements",
    "explicit_unresolved_constraints",
    "filter_ast",
    "product",
    "product_category",
    "category_id",
    "explicit_category_id",
    "category_name",
    "category_taxonomy",
    "taxonomy_aspects",
    "brand",
    "price_max",
    "price_min",
    "price_preference",
    "conditions",
    "currency",
    "search_query",
    "use_case",
    "intended_use",
    "functional_requirement",
    "environmental_context",
    "soft_preferences",
    "excluded_terms",
    "search_evidence",
    "aspect_pills",
    "target_gpu",
    "education_given",
    "state_version",
    "query_version",
    "readiness_outcome",
    "readiness_decision",
    "recommendation_allowed",
    "recommendation_decision",
    "discovered_attributes",
    "unknown_preserved",
    "uncertainty_disclosure",
    "consultation_history",
    "suggested_chips",
    "workflow_status",
    "asked_interview_keys",
)


def reset_state_for_new_task(active_state: Dict[str, Any]) -> Dict[str, Any]:
    """Isolate a new shopping task from any prior task's state, preserving session & routing metadata."""
    extra_preserve = ("conversation_id", "current_task_id", "enable_background_harvesting", "source_message_id")
    preserved = {k: deepcopy(active_state[k]) for k in (*_SESSION_PRESERVED_KEYS, *extra_preserve) if k in active_state}
    for k in _TASK_SCOPED_RESET_KEYS:
        active_state.pop(k, None)
    active_state.clear()
    active_state.update(preserved)
    active_state["screen_items"] = []
    active_state["items"] = []
    active_state["candidates"] = []
    active_state["top_item"] = None
    active_state["aspect_pills"] = []
    active_state["active_selected_item"] = None
    active_state["selected_item_id"] = None
    active_state["is_item_screen_open"] = False
    return active_state


def apply_canonical_refinements(
    *,
    active_state: Dict[str, Any],
    parsed_constraints: Dict[str, Any],
    canonical_turn: CanonicalTurn,
    clean_q: str,
    pending_slot: Optional[Dict[str, Any]],
    removed_fields_from_task: Any = None,
) -> Tuple[Dict[str, Any], bool, bool, Optional[str]]:
    """Apply controlled multi-turn constraint updates without scattered re-parsing mutations.

    Returns (constraints, is_clear_filters, is_remove_filter, removed_filter_name).
    """
    is_clear_filters = MultiTurnMerger.is_clear_filters_intent(clean_q)
    is_remove_filter = MultiTurnMerger.is_remove_filter_intent(clean_q)
    removed_filter_name: Optional[str] = None

    if is_clear_filters and active_state.get("search_query"):
        constraints = MultiTurnMerger.clear_filters(active_state)
    elif is_remove_filter and active_state.get("search_query"):
        removed_filter_name = MultiTurnMerger.extract_field_to_remove(clean_q)
        if removed_filter_name:
            constraints = MultiTurnMerger.remove_constraint(active_state, removed_filter_name)
        else:
            constraints = active_state.copy()
    else:
        is_refine = (
            (
                canonical_turn.operation in {Operation.MODIFY_REQUIREMENTS, Operation.ANSWER_SLOT, Operation.RECOMMEND}
                or bool(active_state.get("search_query"))
            )
            and canonical_turn.topic_relation != "new"
        )
        if is_refine:
            base_state = dict(active_state)
            q_ref_low = clean_q.lower()

            if isinstance(base_state.get("filter_ast"), dict):
                from backend.filters.filter_ast import ast_from_dict, ast_to_dict, remove_attribute_from_ast

                ast_tmp = ast_from_dict(base_state["filter_ast"])
                if parsed_constraints.get("price_max") is not None and base_state.get("price_max") is not None:
                    ast_tmp = remove_attribute_from_ast(ast_tmp, "price")
                if parsed_constraints.get("conditions") and base_state.get("conditions"):
                    ast_tmp = remove_attribute_from_ast(ast_tmp, "condition")
                if re.search(r"\b(?:never\s*mind|forget)\b", q_ref_low) and re.search(
                    r"\b(?:wood|wooden|plastic|mesh|leather|metal|fabric|material)\b", q_ref_low
                ):
                    if ast_tmp is not None:
                        ast_tmp = remove_attribute_from_ast(ast_tmp, "material")
                    base_state = MultiTurnMerger.remove_constraint(base_state, "material")
                base_state["filter_ast"] = ast_to_dict(ast_tmp) if ast_tmp is not None else None
                if base_state["filter_ast"] is None:
                    base_state.pop("filter_ast", None)

            constraints = MultiTurnMerger.merge(base_state, parsed_constraints)
            q_ram_chk = clean_q.lower()
            if re.search(r"\b(?:ram|memory)\b", q_ram_chk) and not re.search(r"\b(?:ssd|hdd|hard\s+drive|storage|nvme)\b", q_ram_chk):
                asp_f = constraints.get("aspect_filters")
                if isinstance(asp_f, dict) and "RAM Size" in asp_f:
                    for st_k in ("Storage Capacity", "SSD Capacity", "Hard Drive Capacity"):
                        if st_k in asp_f and asp_f[st_k] == asp_f["RAM Size"]:
                            asp_f.pop(st_k, None)

            excl_m = re.findall(r"\b(?:exclude|without|no|except|avoid)\s+([a-z0-9\s\-]{2,40}?)(?=$|[.,;]|\band\b|\bor\b)", q_ref_low)
            if excl_m:
                excl_list = list(constraints.get("excluded_terms") or [])
                for term in excl_m:
                    t_clean = term.strip()
                    if t_clean and t_clean not in excl_list:
                        excl_list.append(t_clean)
                constraints["excluded_terms"] = excl_list

            relax_m = re.search(
                r"\b(?:never\s*mind|forget)\s+(?:about\s+|the\s+)?([a-zA-Z0-9\s/&'-]+?)(?:,\s*|\s+)(.+?)\s+(?:is\s+fine\s+too|is\s+fine|is\s+okay|works\s+too|will\s+do|too|also)\b",
                q_ref_low,
            )
            simple_relax_m = (
                re.search(r"\b(?:never\s*mind|forget)\s+(?:about\s+|the\s+)?([a-zA-Z0-9\s/&'-]+?)(?=$|[.,;]|\band\b)", q_ref_low)
                if not relax_m
                else None
            )
            if relax_m or simple_relax_m:
                target_negated = (relax_m.group(1) if relax_m else simple_relax_m.group(1)).strip()
                target_alt = relax_m.group(2).strip() if relax_m else None
                is_additive = bool(relax_m and any(w in q_ref_low for w in ("fine too", "also", "works too", "too")))

                relaxed_list = list(constraints.get("_relaxed_attributes") or [])
                if target_negated and target_negated not in relaxed_list:
                    relaxed_list.append(target_negated)
                constraints["_relaxed_attributes"] = relaxed_list

                if constraints.get("search_query") and target_negated:
                    widened_q = " ".join(
                        re.sub(rf"\b{re.escape(target_negated)}\b", "", str(constraints["search_query"]), flags=re.I).split()
                    ).strip()
                    if widened_q:
                        constraints["search_query"] = widened_q

                constraints["requirements"] = [
                    r for r in (constraints.get("requirements") or [])
                    if str(r.get("field", "")).lower() != target_negated.lower()
                    and str(r.get("value", "")).lower() != target_negated.lower()
                ]

                target_aspect_key = None
                for asp_k, asp_vals in list((constraints.get("aspect_filters") or {}).items()):
                    val_strs = [str(v).lower() for v in asp_vals] if isinstance(asp_vals, list) else [str(asp_vals).lower()]
                    if target_negated.lower() in asp_k.lower() or any(target_negated.lower() in v for v in val_strs):
                        target_aspect_key = asp_k
                        break

                if target_aspect_key:
                    if target_alt:
                        new_vals = [target_alt.title()]
                        if is_additive:
                            old_vals = constraints["aspect_filters"].get(target_aspect_key, [])
                            new_vals = list(dict.fromkeys(old_vals + new_vals))
                        constraints.setdefault("aspect_filters", {})[target_aspect_key] = new_vals
                        constraints.setdefault("raw_aspects", {})[target_aspect_key] = new_vals
                    else:
                        constraints.get("aspect_filters", {}).pop(target_aspect_key, None)
                        constraints.get("raw_aspects", {}).pop(target_aspect_key, None)

                if isinstance(constraints.get("filter_ast"), dict) and target_aspect_key:
                    from backend.filters.filter_ast import (
                        ComparisonOperator,
                        FilterAST,
                        LogicalOperator,
                        ast_from_dict,
                        ast_to_dict,
                        condition as _ast_cond,
                        group as _ast_grp,
                        merge_filter_asts,
                        remove_attribute_from_ast,
                    )

                    cur_ast = remove_attribute_from_ast(ast_from_dict(constraints["filter_ast"]), target_aspect_key)
                    if target_alt:
                        alt_nodes = [_ast_cond(target_aspect_key, ComparisonOperator.EQ, target_alt.title())]
                        if is_additive:
                            alt_nodes.append(_ast_cond(target_aspect_key, ComparisonOperator.EQ, target_negated.title()))
                        alt_expr = alt_nodes[0] if len(alt_nodes) == 1 else _ast_grp(LogicalOperator.OR, *alt_nodes)
                        alt_ast = FilterAST(root=alt_expr)
                        cur_ast = merge_filter_asts(cur_ast, alt_ast) if cur_ast is not None else alt_ast
                    if cur_ast is not None:
                        constraints["filter_ast"] = ast_to_dict(cur_ast)
                    else:
                        constraints.pop("filter_ast", None)

            soft_pref_matches = re.findall(
                r"\b(?:comfortable|comfort|ergonomic|cushioned?|cushioning|lumbar|supportive|armrests?|adjustable|"
                r"waterproof|water-resistant|weatherproof|durable|lightweight|compact|portable|heavy-duty|"
                r"quiet|silent|breathable|insulated|thermal|fast|efficient|wireless|rechargeable)\b",
                q_ref_low,
            )
            if soft_pref_matches:
                prefs = list(constraints.get("soft_preferences") or [])
                for tok in soft_pref_matches:
                    clean_tok = tok.rstrip("s") if tok.endswith("rests") else tok
                    if clean_tok not in prefs:
                        prefs.append(clean_tok)
                constraints["soft_preferences"] = prefs

            if re.search(r"\b(?:better\s+(?:seller\s+)?ratings?|better\s+reviews?|higher\s+rated|top\s+rated|trusted\s+seller)\b", q_ref_low):
                constraints["min_seller_rating"] = max(float(constraints.get("min_seller_rating") or 0.0), 98.0)
                constraints["sort"] = constraints.get("sort") or "best_match"

            if re.search(r"\b(?:better\s+(?:deal|price|value)|lower\s+price)\b", q_ref_low):
                constraints["price_preference"] = "cheap"
                constraints["sort"] = "price"

            slot_reply = MultiTurnMerger.resolve_conversational_slot_reply(clean_q, {**active_state, "pending_slot": pending_slot})
            if slot_reply:
                if slot_reply["type"] == "condition":
                    constraints["conditions"] = [slot_reply["value"]]
                elif slot_reply["type"] == "aspect":
                    constraints.setdefault("aspect_filters", {})[slot_reply["aspect_name"]] = [slot_reply["value"]]
                    constraints.setdefault("raw_aspects", {})[slot_reply["aspect_name"]] = [slot_reply["value"]]
                    if slot_reply["aspect_name"].lower() == "brand":
                        constraints["brand"] = slot_reply["value"]
                elif slot_reply["type"] == "toggle":
                    constraints[slot_reply["field"]] = slot_reply["value"]
                elif slot_reply["type"] == "price_cap":
                    constraints["price_max"] = slot_reply["value"]
                elif slot_reply["type"] == "price_pivot":
                    constraints["price_preference"] = slot_reply["price_preference"]
                    constraints["sort"] = slot_reply["sort"]
                elif slot_reply["type"] == "rating_pivot":
                    constraints["sort"] = slot_reply.get("sort", "best_match")
                    constraints["authorized_seller"] = True
                constraints.pop("pending_slot", None)
        else:
            constraints = parsed_constraints

    if removed_fields_from_task:
        if active_state.get("filter_ast") is not None:
            constraints["filter_ast"] = active_state["filter_ast"]
        else:
            constraints.pop("filter_ast", None)

    if (
        not is_clear_filters
        and not is_remove_filter
        and canonical_turn.topic_relation != "new"
        and active_state.get("conditions")
        and not constraints.get("conditions")
    ):
        constraints["conditions"] = list(active_state["conditions"])

    constraints = apply_patch(constraints, canonical_turn.patch)
    if canonical_turn.search_text and not constraints.get("search_query"):
        constraints["search_query"] = canonical_turn.search_text
    if canonical_turn.category.id and not constraints.get("category_id"):
        constraints["category_id"] = canonical_turn.category.id
    if canonical_turn.category.name and not constraints.get("product_category"):
        constraints["product_category"] = canonical_turn.category.name
    constraints["canonical_turn"] = canonical_turn.model_dump(mode="json")

    return constraints, is_clear_filters, is_remove_filter, removed_filter_name
