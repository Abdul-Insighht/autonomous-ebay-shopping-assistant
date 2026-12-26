"""Universal Shopping Task and Session Manager.

Implements the multi-task per conversation architecture:
- 1 Conversation -> N Shopping Tasks (independent lifecycle).
- Switching categories automatically pauses the current task and creates or restores tasks.
- Returning to a previous category restores its full state and recommendations.
- Inactivity session expiry (30 mins) never drops the conversation or shopping tasks.
- Structured task state with optimistic versioning.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from backend.conversation.task_resolver import TaskResolution, TaskResolutionAction, TaskResolver
from backend.memory.store import (
    DEFAULT_SESSION_TTL_SECONDS,
    TASK_STATUS_ACTIVE,
    TASK_STATUS_COMPLETED,
    TASK_STATUS_PAUSED,
    BlueprintStore,
    get_store,
)


@dataclass
class TaskTurnResult:
    action: str  # "CREATED", "RESTORED", "UPDATED_INTENT", "CONTINUED"
    task_id: str
    task_state: Dict[str, Any]
    active_task: Dict[str, Any]
    paused_tasks: List[Dict[str, Any]]
    explanation: str
    resolution: TaskResolution


class ShoppingTaskManager:
    """Manages multi-category shopping tasks and active sessions."""

    def __init__(self, store: Optional[BlueprintStore] = None, integrity_check=None) -> None:
        self._store = store
        self._integrity_check = integrity_check
        self._processed_turns: Dict[str, TaskTurnResult] = {}

    @property
    def store(self) -> BlueprintStore:
        if self._store is None:
            self._store = get_store()
        return self._store

    def handle_turn(
        self,
        conversation_id: str,
        user_id: str,
        user_message: str,
        session_id: Optional[str] = None,
        precomputed_resolution: Optional[TaskResolution] = None,
        interpretation: Optional[Any] = None,
        turn_id: Optional[str] = None,
    ) -> TaskTurnResult:
        from backend.memory.store import TaskVersionConflict

        if turn_id and turn_id in self._processed_turns:
            return self._processed_turns[turn_id]

        # Resolve taxonomy before taking a write lock. Recheck the complete task
        # snapshot inside the transaction so a concurrent turn cannot redirect it.
        for attempt in range(3):
            active = self.store.get_active_task(conversation_id)
            tasks = self.store.list_tasks(conversation_id)
            snapshot = sorted((t["id"], t.get("version"), t.get("status")) for t in tasks)
            resolution = (
                precomputed_resolution
                if (attempt == 0 and precomputed_resolution is not None)
                else TaskResolver.resolve(user_message, active, tasks, interpretation=interpretation)
            )
            target_id = resolution.target_task_id or (active or {}).get("id")
            if (resolution.action != TaskResolutionAction.CREATE_TASK and target_id
                    and self._integrity_check and self._integrity_check(target_id)):
                objective = TaskResolver._extract_product_objective(user_message, user_message)
                if (resolution.action != TaskResolutionAction.RESTORE_TASK
                        and objective.get("has_search_verb") and objective.get("core_product")):
                    resolution = TaskResolver.resolve(user_message, None, [], interpretation=interpretation)
                else:
                    resolution = TaskResolution(
                        action=TaskResolutionAction.CLARIFY,
                        clarification_question=("This saved search mixes requirements from different products. "
                                                "What product and requirements should I use for a fresh search?"),
                        reason="Historical task has conflicting product ownership",
                    )
            with self.store.transaction() as conn:
                sql = "SELECT id, user_id FROM conversations WHERE id = ?"
                if self.store.dialect == "postgresql":
                    sql += " FOR UPDATE"
                conversation = conn.execute(sql, (conversation_id,)).fetchone()
                if not conversation or conversation["user_id"] != user_id:
                    raise ValueError("Shopping conversation does not belong to this user")
                current = self.store.list_tasks(conversation_id)
                if snapshot != sorted((t["id"], t.get("version"), t.get("status")) for t in current):
                    continue
                res = self._handle_turn(conversation_id, user_id, user_message, session_id, resolution)
                if turn_id:
                    self._processed_turns[turn_id] = res
                return res
        raise TaskVersionConflict("Conversation changed while resolving the shopping task")

    def _handle_turn(
        self,
        conversation_id: str,
        user_id: str,
        user_message: str,
        session_id: Optional[str] = None,
        resolution: Optional[TaskResolution] = None,
    ) -> TaskTurnResult:
        """Process an incoming conversational turn, route to the correct task, and return state."""
        # 1. Fetch current active task and all conversation tasks
        active_task = self.store.get_active_task(conversation_id)
        all_tasks = self.store.list_tasks(conversation_id)

        # 2. Resolve lifecycle action via TaskResolver
        resolution = resolution or TaskResolver.resolve(
            message=user_message,
            active_task=active_task,
            existing_tasks=all_tasks,
        )

        explanation = resolution.clarification_question or resolution.reason
        action_name = resolution.action.value

        # 3. Execute Resolution
        if resolution.action == TaskResolutionAction.CLARIFY:
            # Ambiguous task restoration or intent; preserve current state untouched
            current_active = active_task
            action_name = "CLARIFICATION_REQUIRED"

        elif resolution.action == TaskResolutionAction.RESTORE_TASK:
            # Pause current active task if distinct
            if active_task and active_task["id"] != resolution.target_task_id:
                self.store.pause_task(active_task["id"])

            target_id = resolution.target_task_id or ""
            resumed = self.store.resume_task(target_id)
            updates = self._build_state_updates(target_id, resolution)
            if updates:
                self.store.update_task_state(target_id, **updates)
            current_active = self.store.get_task(target_id) or resumed
            action_name = "RESTORED"

        elif resolution.action == TaskResolutionAction.CREATE_TASK:
            # Create a brand new task (pausing current active task)
            new_task = self.store.create_task(
                conversation_id=conversation_id,
                user_id=user_id,
                category_id=resolution.category_id,
                category_name=resolution.category_name,
                search_query=resolution.search_query,
                intent=resolution.intent,
                purchase_stage=resolution.purchase_stage,
                pause_other_tasks=True,
            )

            updates = self._build_state_updates(new_task["id"], resolution, is_new=True)
            if updates:
                self.store.update_task_state(new_task["id"], **updates)

            current_active = self.store.get_task(new_task["id"])
            action_name = "CREATED"

        elif resolution.action == TaskResolutionAction.UPDATE_INTENT:
            target_id = resolution.target_task_id or (active_task["id"] if active_task else "")
            updates = self._build_state_updates(target_id, resolution)
            updates["intent"] = resolution.intent
            updates["purchase_stage"] = resolution.purchase_stage

            self.store.update_task_state(target_id, **updates)
            current_active = self.store.get_task(target_id)
            action_name = "UPDATED_INTENT"

        else:  # CONTINUE_TASK
            target_id = resolution.target_task_id or (active_task["id"] if active_task else "")
            updates = self._build_state_updates(target_id, resolution)
            if resolution.comparison_indexes and active_task:
                # If active product IDs exist, resolve comparison product IDs
                active_ids = (self.store.get_task_state(target_id) or {}).get("active_product_ids", [])
                cmp_ids = [active_ids[i] for i in resolution.comparison_indexes if i < len(active_ids)]
                if cmp_ids:
                    updates["comparison_product_ids"] = cmp_ids

            if updates:
                self.store.update_task_state(target_id, **updates)

            current_active = self.store.get_task(target_id) if target_id else active_task
            action_name = "CONTINUED"

        # 4. Refresh session touch timestamp if session provided
        current_task_id = current_active["id"] if current_active else None
        if session_id:
            self.touch_session(session_id, user_id, conversation_id, current_task_id)

        # 5. Gather paused tasks and build full structured canonical state
        all_now = self.store.list_tasks(conversation_id)
        paused = [t for t in all_now if t.get("status") == TASK_STATUS_PAUSED]
        canonical_state = self.store.get_task_state(current_task_id) if current_task_id else {}

        return TaskTurnResult(
            action=action_name,
            task_id=current_task_id or "",
            task_state=canonical_state or {},
            active_task=current_active or {},
            paused_tasks=paused,
            explanation=explanation,
            resolution=resolution,
        )

    def _build_state_updates(
        self,
        task_id: str,
        resolution: TaskResolution,
        is_new: bool = False,
    ) -> Dict[str, Any]:
        """Build state updates while safely merging cumulative lists and nested FilterAST trees."""
        import json as _json_mod

        updates: Dict[str, Any] = {}
        existing_state = {} if is_new else (self.store.get_task_state(task_id) or {})

        raw_task = {} if is_new else (self.store.get_task(task_id) or {})
        raw_state_json = raw_task.get("state_json")
        if isinstance(raw_state_json, str) and raw_state_json.strip():
            try:
                state_payload = _json_mod.loads(raw_state_json)
                if not isinstance(state_payload, dict):
                    state_payload = {}
            except Exception:
                state_payload = {}
        elif isinstance(raw_state_json, dict):
            state_payload = dict(raw_state_json)
        else:
            state_payload = {}

        if not is_new and getattr(resolution, "clear_all_filters", False):
            identity_keys = {"product", "intended_use", "product_subtype", "subtype_resolved"}
            for c in self.store.get_constraints(task_id, active_only=True):
                ckey = c.get("requirement_key")
                if ckey and ckey not in identity_keys:
                    self.store.remove_constraint(task_id, ckey)
            self.store.update_task(task_id, {"budget_max": None, "budget_min": None})
            state_payload["filter_ast"] = None
            updates["state_json"] = state_payload
            return updates

        if not is_new and getattr(resolution, "removed_fields", None):
            from backend.filters.filter_ast import (
                ast_from_dict,
                ast_to_dict,
                canonical_attribute_name,
                remove_attribute_from_ast,
            )

            removed_list = list(resolution.removed_fields or [])
            canon_removed = {canonical_attribute_name(rf) for rf in removed_list}
            if "price" in canon_removed:
                self.store.update_task(task_id, {"budget_max": None, "budget_min": None})

            for c in self.store.get_constraints(task_id, active_only=True):
                ckey = str(c.get("requirement_key") or "")
                clow = ckey.lower()
                ccanon = canonical_attribute_name(clow)
                if (
                    ccanon in canon_removed
                    or ("price" in canon_removed and clow in {"budget", "budget_min", "budget_max", "price"})
                    or ("condition" in canon_removed and clow in {"condition", "conditions"})
                    or ("exclusion" in canon_removed and clow == "exclusions")
                ):
                    self.store.remove_constraint(task_id, ckey)

            prior_ast_dict = existing_state.get("filter_ast")
            if isinstance(prior_ast_dict, dict):
                cur_ast = ast_from_dict(prior_ast_dict)
                for rf in removed_list:
                    if cur_ast is not None:
                        cur_ast = remove_attribute_from_ast(cur_ast, rf)
                state_payload["filter_ast"] = ast_to_dict(cur_ast) if cur_ast is not None else None
                updates["state_json"] = state_payload

            if not resolution.extracted_requirements and resolution.extracted_budget is None and not resolution.filter_ast:
                return updates

        if resolution.extracted_budget is not None:
            updates["budget"] = resolution.extracted_budget
            # Keep requirements['budget'] synchronized on budget updates
            reqs_with_budget = dict(resolution.extracted_requirements or {})
            reqs_with_budget["budget"] = float(resolution.extracted_budget)
        else:
            reqs_with_budget = dict(resolution.extracted_requirements or {})

        if reqs_with_budget:
            if not is_new and "exclusions" in reqs_with_budget:
                prior_exclusions = list((existing_state.get("requirements") or {}).get("exclusions") or [])
                new_exclusions = list(reqs_with_budget["exclusions"] or [])
                merged = list(prior_exclusions)
                for ex in new_exclusions:
                    if ex not in merged:
                        merged.append(ex)
                reqs_with_budget["exclusions"] = merged
            updates["requirements"] = reqs_with_budget

        incoming_ast_dict = getattr(resolution, "filter_ast", None)
        if isinstance(incoming_ast_dict, dict):
            prior_ast_dict = existing_state.get("filter_ast")
            if is_new or not isinstance(prior_ast_dict, dict):
                state_payload["filter_ast"] = incoming_ast_dict
            else:
                from backend.filters.filter_ast import ast_from_dict, ast_to_dict, merge_filter_asts

                merged_ast = merge_filter_asts(
                    ast_from_dict(prior_ast_dict),
                    ast_from_dict(incoming_ast_dict),
                )
                state_payload["filter_ast"] = ast_to_dict(merged_ast) if merged_ast is not None else None
            updates["state_json"] = state_payload

        return updates

    def touch_session(
        self,
        session_id: str,
        user_id: str,
        conversation_id: str,
        active_task_id: Optional[str] = None,
        ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
    ) -> Dict[str, Any]:
        """Record or update active session activity with rolling TTL."""
        return self.store.create_or_touch_session(
            session_id=session_id,
            user_id=user_id,
            conversation_id=conversation_id,
            active_task_id=active_task_id,
            ttl_seconds=float(ttl_seconds),
        )

    def is_session_expired(self, session_id: str) -> bool:
        """Check whether an active session has expired."""
        sess = self.store.get_session(session_id)
        if not sess:
            return True
        return float(sess.get("expires_at") or 0) < time.time()

    def get_canonical_task_state(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve the canonical JSON representation of a shopping task."""
        return self.store.get_task_state(task_id)

    def list_user_tasks(self, conversation_id: str) -> List[Dict[str, Any]]:
        """List all tasks (Active, Paused, Completed) for a conversation."""
        return self.store.list_tasks(conversation_id)
