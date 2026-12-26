"""
Evidence Sufficiency Checker (V5 spec Section A3, A4, G1).

Determines whether cached/persisted search evidence is sufficient to answer
an incoming turn without re-querying eBay. Returns a deterministic status:

  SUFFICIENT        - Cached evidence covers all mandatory constraints; reuse locally.
  PARTIALLY_SUFFICIENT - Some evidence cached but not all constraints evaluable locally;
                        targeted hydration may resolve.
  STALE             - Cached evidence exists but is past its freshness TTL.
  INSUFFICIENT      - No cached evidence, or cached evidence doesn't cover query constraints.
  NEW_OBJECTIVE     - Query is about a new product/category, not a refinement of existing evidence.

The result includes reasons, missing fields, stale fields, candidate coverage,
and a recommended next operation. Deterministic and testable.

Key invariants:
- Missing evidence is never treated as verified compliance (AGENTS.md invariant 7)
- Existing fresh evidence is reused when sufficient (invariant 9)
- Database is durable truth; Redis is cache only (invariant 8)
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from artemis.core.logger import get_logger
from artemis.memory.database import db_manager
from artemis.memory.supermemory import SuperMemoryManager as SM

logger = get_logger("evidence_sufficiency")


class SufficiencyStatus(str, Enum):
    """Evidence sufficiency statuses (V5 spec Section A3)."""

    SUFFICIENT = "SUFFICIENT"
    PARTIALLY_SUFFICIENT = "PARTIALLY_SUFFICIENT"
    STALE = "STALE"
    INSUFFICIENT = "INSUFFICIENT"
    NEW_OBJECTIVE = "NEW_OBJECTIVE"


class RecommendedAction(str, Enum):
    """Recommended next operation based on sufficiency result."""

    REUSE_CACHE = "reuse_cache"              # Serve from cached evidence only
    LOCAL_FILTER = "local_filter"            # Apply local filters to cached pool
    TARGETED_HYDRATION = "targeted_hydration"  # Hydrate only missing fields for candidates
    REFRESH_STALE = "refresh_stale"          # Re-fetch stale evidence
    NEW_SEARCH = "new_search"                # Full eBay Browse search
    RESTORE_TASK = "restore_task"            # Restore prior task's evidence
    CREATE_TASK = "create_task"              # New objective -> new task + discovery


@dataclass
class SufficiencyResult:
    """Result of an evidence sufficiency check."""

    status: SufficiencyStatus
    reasons: list[str] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    stale_fields: list[str] = field(default_factory=list)
    candidate_count: int = 0
    candidate_coverage: float = 0.0  # 0.0 - 1.0 fraction of constraints covered by evidence
    recommended_action: RecommendedAction = RecommendedAction.NEW_SEARCH
    cache_ttl_seconds: int = 900
    intent_id: Optional[str] = None
    search_query: Optional[str] = None


class EvidenceSufficiencyChecker:
    """
    Evaluates whether existing cached/persisted evidence can satisfy
    an incoming turn without a new eBay API call.
    """

    def __init__(self, cache_ttl_seconds: int = 900) -> None:
        self.cache_ttl_seconds = cache_ttl_seconds

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def check(
        self,
        *,
        intent_id: Optional[str],
        search_query: str,
        category_id: Optional[str],
        constraints: dict[str, Any],
        active_state: Optional[dict[str, Any]] = None,
        is_new_objective: bool = False,
    ) -> SufficiencyResult:
        """
        Determine evidence sufficiency for the given turn.

        Parameters:
          intent_id:        Active shopping intent (if any)
          search_query:     Current user query text
          category_id:      Resolved category ID
          constraints:      Normalized constraints/requirements for this turn
          active_state:     Current active session state (may include cached items)
          is_new_objective: True if the turn expresses a new product/category objective

        Returns a SufficiencyResult with status, reasons, and recommended action.
        """
        reasons: list[str] = []
        missing_fields: list[str] = []
        stale_fields: list[str] = []
        candidate_count = 0
        coverage = 0.0
        recommended = RecommendedAction.NEW_SEARCH

        # ------------------------------------------------------------------
        # 1. NEW_OBJECTIVE: new product/category -> always needs discovery
        # ------------------------------------------------------------------
        if is_new_objective:
            return SufficiencyResult(
                status=SufficiencyStatus.NEW_OBJECTIVE,
                reasons=["New product/category objective detected; existing evidence not applicable"],
                missing_fields=[],
                stale_fields=[],
                candidate_count=0,
                candidate_coverage=0.0,
                recommended_action=RecommendedAction.CREATE_TASK,
                intent_id=intent_id,
                search_query=search_query,
            )

        # ------------------------------------------------------------------
        # 2. No intent / no cached evidence -> INSUFFICIENT
        # ------------------------------------------------------------------
        if not intent_id:
            return SufficiencyResult(
                status=SufficiencyStatus.INSUFFICIENT,
                reasons=["No active shopping intent; no cached evidence to reuse"],
                missing_fields=list(self._required_fields(constraints)),
                stale_fields=[],
                candidate_count=0,
                candidate_coverage=0.0,
                recommended_action=RecommendedAction.NEW_SEARCH,
                intent_id=None,
                search_query=search_query,
            )

        # ------------------------------------------------------------------
        # 3. Load cached evidence from durable store
        # ------------------------------------------------------------------
        evidence = db_manager.get_search_evidence(intent_id)
        if not evidence:
            return SufficiencyResult(
                status=SufficiencyStatus.INSUFFICIENT,
                reasons=["No search evidence persisted for this intent"],
                missing_fields=list(self._required_fields(constraints)),
                stale_fields=[],
                candidate_count=0,
                candidate_coverage=0.0,
                recommended_action=RecommendedAction.NEW_SEARCH,
                intent_id=intent_id,
                search_query=search_query,
            )

        cached_items = evidence.get("cached_items") or []
        candidate_count = len(cached_items)
        created_at = float(evidence.get("created_at") or 0)
        age_seconds = time.time() - created_at

        # ------------------------------------------------------------------
        # 4. STALE: evidence past TTL
        # ------------------------------------------------------------------
        if age_seconds > self.cache_ttl_seconds:
            stale_fields = ["search_evidence"]
            reasons.append(
                f"Cached evidence is {age_seconds:.0f}s old (TTL: {self.cache_ttl_seconds}s); "
                f"prices/stock may have drifted"
            )
            return SufficiencyResult(
                status=SufficiencyStatus.STALE,
                reasons=reasons,
                missing_fields=list(self._required_fields(constraints)),
                stale_fields=stale_fields,
                candidate_count=candidate_count,
                candidate_coverage=0.0,
                recommended_action=RecommendedAction.REFRESH_STALE,
                intent_id=intent_id,
                search_query=search_query,
            )

        # ------------------------------------------------------------------
        # 5. Check if constraints are a valid narrowing of cached evidence
        #    (reuse SuperMemoryManager.is_valid_narrowing)
        # ------------------------------------------------------------------
        cache_meta = (evidence.get("deals") or {}).get("cache_meta") or {}
        old_key = cache_meta.get("cache_key")
        if not old_key:
            # No cache key stored; cannot verify narrowing -> INSUFFICIENT
            reasons.append("No cache key metadata; cannot verify constraint compatibility")
            return SufficiencyResult(
                status=SufficiencyStatus.INSUFFICIENT,
                reasons=reasons,
                missing_fields=list(self._required_fields(constraints)),
                stale_fields=[],
                candidate_count=candidate_count,
                candidate_coverage=0.0,
                recommended_action=RecommendedAction.NEW_SEARCH,
                intent_id=intent_id,
                search_query=search_query,
            )

        new_key = SM.build_cache_key(
            {
                **constraints,
                "search_query": search_query,
                "category_id": category_id,
                "intent_id": intent_id,
            }
        )

        if not SM.is_valid_narrowing(old_key, new_key):
            # Constraints widen or change the search window -> need live search
            changed = self._diff_constraints(old_key, new_key)
            reasons.append(
                "New constraints are not a valid narrowing of cached evidence; "
                f"changed fields: {', '.join(changed) if changed else 'unknown'}"
            )
            missing_fields = list(self._required_fields(constraints))
            return SufficiencyResult(
                status=SufficiencyStatus.INSUFFICIENT,
                reasons=reasons,
                missing_fields=missing_fields,
                stale_fields=[],
                candidate_count=candidate_count,
                candidate_coverage=0.0,
                recommended_action=RecommendedAction.NEW_SEARCH,
                intent_id=intent_id,
                search_query=search_query,
            )

        # ------------------------------------------------------------------
        # 6. Check local evaluability of mandatory constraints
        # ------------------------------------------------------------------
        mandatory_fields = self._mandatory_fields(constraints)
        local_evaluable = self._local_evaluable_fields()
        covered = [f for f in mandatory_fields if f in local_evaluable]
        missing = [f for f in mandatory_fields if f not in local_evaluable]

        coverage = len(covered) / len(mandatory_fields) if mandatory_fields else 1.0

        if missing:
            missing_fields.extend(missing)
            reasons.append(
                f"{len(missing)} mandatory constraint(s) cannot be evaluated locally: "
                f"{', '.join(missing)}"
            )

        if candidate_count == 0:
            reasons.append("Cached evidence pool is empty")
            return SufficiencyResult(
                status=SufficiencyStatus.INSUFFICIENT,
                reasons=reasons,
                missing_fields=missing_fields,
                stale_fields=[],
                candidate_count=0,
                candidate_coverage=coverage,
                recommended_action=RecommendedAction.NEW_SEARCH,
                intent_id=intent_id,
                search_query=search_query,
            )

        # ------------------------------------------------------------------
        # 7. Determine final status
        # ------------------------------------------------------------------
        if not missing_fields:
            status = SufficiencyStatus.SUFFICIENT
            reasons.append(
                f"All {len(mandatory_fields)} mandatory constraint(s) covered by fresh cached evidence "
                f"({candidate_count} candidates)"
            )
            recommended = RecommendedAction.LOCAL_FILTER
        elif coverage >= 0.5:
            status = SufficiencyStatus.PARTIALLY_SUFFICIENT
            reasons.append(
                f"{len(covered)}/{len(mandatory_fields)} mandatory constraint(s) covered locally; "
                f"{len(missing)} need hydration"
            )
            recommended = RecommendedAction.TARGETED_HYDRATION
        else:
            status = SufficiencyStatus.INSUFFICIENT
            reasons.append(
                f"Only {len(covered)}/{len(mandatory_fields)} mandatory constraint(s) covered locally"
            )
            recommended = RecommendedAction.NEW_SEARCH

        return SufficiencyResult(
            status=status,
            reasons=reasons,
            missing_fields=missing_fields,
            stale_fields=stale_fields,
            candidate_count=candidate_count,
            candidate_coverage=coverage,
            recommended_action=recommended,
            intent_id=intent_id,
            search_query=search_query,
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    # System / session metadata keys that are NOT buyer constraints
    NON_CONSTRAINT_KEYS = {
        "intent_id", "session_id", "state_version", "expected_state_version",
        "created_at", "updated_at", "preference_discovery_turns",
        "preference_discovery_completed", "category_interview_completed",
        "prerequisite_completed", "interview_stage", "pending_slot",
        "pending_question", "pending_category", "known_preferences",
        "preference_states", "preference_answers", "search_evidence",
        "items", "displayed_items", "candidates", "raw_count", "verified_count",
        "speech_response", "suggested_chips", "interview_ack_speech",
        "consultation_mode", "is_interview", "is_product_clarification",
        "interview_category", "advisory_mode", "recommendation_allowed",
        "interview_needed", "unexplored_aspects", "ranked_deals", "from_cache",
        "sufficiency", "action", "query", "_product", "_schema_key",
        "category_disambiguation_asked", "product_type_clarified",
        "subtype_resolved", "category_taxonomy", "taxonomy_aspects",
        "search_query", "category_id", "product_category", "product",
        "canonical_turn", "raw_aspects", "screen_items", "top_item",
        "active_selected_item", "selected_item_id", "readiness_outcome",
        "readiness_decision", "discovered_attributes", "asked_interview_keys",
        "workflow_status", "soft_preferences", "excluded_terms", "use_case",
        "intended_use", "sort", "filter_ast", "llm_context",
        "saved_preferences", "long_term_preferences", "catalog_intelligence",
        "current_task_id", "conversation_id", "enable_background_harvesting",
        "browse_params", "browse_next_offset", "browse_seen_ids",
        "resolved_filters", "discovery_report", "display_batch_id",
        "product_subtype", "product_family",
        # Internal runtime/audit/state keys that are not buyer search constraints
        "browse_environment", "pending_interview_question", "asked_optional_count",
        "canonical_intent", "aspect_pills", "device_id", "recommendation_decision",
        "is_item_screen_open", "validation_audit", "source_message_id",
        "lifecycle_stage", "unknown_preserved", "constraint_provenance",
        "available_filters", "constraint_report", "user_id",
        "unsupported_filter_notice", "current_task_state", "current_activity",
        "unsupported_filters", "search_fingerprint", "grounded_filters",
        "uncertainty_disclosure", "search_diagnosis", "query_version",
        "task_id", "marketplace", "top_mismatch_reasons",
        "explicit_functional_purpose", "category_name", "consultation_history",
        "search_ready", "market_analytics", "_turn_id", "last_completed_operation",
        "placement", "_strict_discovery", "raw_query", "_measurements",
        "measurements", "quality_discovery_asked", "fact_verdicts",
        "unverified_functional_fallback", "verification_summary",
    }

    @classmethod
    def _required_fields(cls, constraints: dict[str, Any]) -> set[str]:
        """Fields that define search requirements (from constraints) dynamically."""
        fields: set[str] = set()
        for k, v in constraints.items():
            if k in {"search_query", "category_id"}:
                fields.add(k)
            elif k not in cls.NON_CONSTRAINT_KEYS and v is not None and v != "" and v != [] and v != {}:
                fields.add(k)
        return fields

    @classmethod
    def _mandatory_fields(cls, constraints: dict[str, Any]) -> set[str]:
        """Dynamically identifies all mandatory (hard) buyer constraints without hardcoded lists."""
        fields: set[str] = set()
        for k, v in constraints.items():
            if k in cls.NON_CONSTRAINT_KEYS:
                continue
            if v is not None and v != "" and v != [] and v != {}:
                fields.add(k)
        return fields

    @classmethod
    def _local_evaluable_fields(cls) -> set[str]:
        """Constraint fields that can be evaluated from cached item evidence without API calls."""
        return {
            "price_max", "price_min", "brand", "conditions",
            "aspect_filters", "free_shipping", "returns_accepted",
            "buying_format", "buying_option", "item_location",
            "seller", "deals_and_savings", "model", "specifications",
            "material", "color", "size", "dimensions", "department",
            "currency", "country",
        }

    @staticmethod
    def _diff_constraints(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
        """Return fields whose values differ between old and new constraint keys."""
        changed: list[str] = []
        all_keys = set(old.keys()) | set(new.keys())
        for k in sorted(all_keys):
            ov = old.get(k)
            nv = new.get(k)
            if ov != nv:
                changed.append(k)
        return changed


# Module-level singleton for convenience
evidence_sufficiency = EvidenceSufficiencyChecker()
