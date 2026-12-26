"""
Eligibility Gate (V5 spec Section G1, G2).

Separates eligibility evaluation from preference ranking. For each mandatory
constraint, produces PASS / FAIL / UNKNOWN with evidence references and rationale:

  PASS    - source evidence supports satisfaction
  FAIL    - source evidence supports non-satisfaction
  UNKNOWN - evidence missing, stale, ambiguous, or conflicting

Invariants:
- Do not classify unknown as pass (AGENTS.md invariant 7)
- Only confirmed eligible candidates compete for recommendation (G2)
- Unknown candidates may be shown separately as "needs verification" (G2)
- Eligibility is deterministic and evidence-grounded; ranking is a separate concern

Uses FilterASTEvaluator for local 3-valued evaluation against listing evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from backend.domain.contracts import Requirement
from backend.filters.filter_ast import (
    ComparisonOperator,
    FilterAST,
    FilterConditionNode,
    FilterGroupNode,
    and_,
    condition,
)
from backend.filters.filter_ast_evaluator import EvalResult, FilterASTEvaluator


@dataclass
class ConstraintDecision:
    """Eligibility decision for a single constraint on a single item."""

    constraint_field: str
    constraint_operator: str
    constraint_value: Any
    status: str  # PASS | FAIL | UNKNOWN
    reason_code: str
    evidence_fact_ids: tuple[str, ...] = ()
    rationale: str = ""


@dataclass
class ItemEligibility:
    """Eligibility outcome for a single item."""

    item_id: str
    item: dict[str, Any]
    eligible: bool  # True only if ALL mandatory constraints PASS
    needs_verification: bool  # True if any constraint is UNKNOWN (no FAIL)
    ineligible: bool  # True if any constraint FAILS
    decisions: list[ConstraintDecision] = field(default_factory=list)
    passed_count: int = 0
    failed_count: int = 0
    unknown_count: int = 0

    @property
    def all_pass(self) -> bool:
        return self.eligible and not self.needs_verification and not self.ineligible


@dataclass
class EligibilityGateResult:
    """Result of running the EligibilityGate over a candidate pool."""

    eligible: list[ItemEligibility] = field(default_factory=list)
    needs_verification: list[ItemEligibility] = field(default_factory=list)
    ineligible: list[ItemEligibility] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.eligible) + len(self.needs_verification) + len(self.ineligible)

    @property
    def eligible_ids(self) -> list[str]:
        return [i.item_id for i in self.eligible]


class EligibilityGate:
    """
    Evaluates mandatory constraints against listing evidence, separating
    eligibility from ranking.

    Usage:
        gate = EligibilityGate()
        ast = FilterAST(root=and_(condition('brand','eq','HP'), condition('price','lte',600,'USD')))
        result = gate.evaluate(items, ast)
        # result.eligible   -> items that pass all mandatory constraints
        # result.needs_verification -> items with unknown evidence
        # result.ineligible -> items that fail at least one constraint
    """

    def __init__(self, evaluator: Optional[FilterASTEvaluator] = None) -> None:
        self.evaluator = evaluator or FilterASTEvaluator()

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def evaluate(
        self,
        items: list[dict[str, Any]],
        ast: FilterAST,
    ) -> EligibilityGateResult:
        """
        Evaluate all items against the FilterAST of mandatory constraints.

        Returns an EligibilityGateResult with three mutually exclusive lists:
        eligible, needs_verification, ineligible.
        """
        result = EligibilityGateResult()

        for item in items:
            item_id = str(item.get("itemId") or item.get("id") or "unknown")
            eval_result = self.evaluator.evaluate(ast, item)

            item_elig = ItemEligibility(
                item_id=item_id,
                item=item,
                eligible=False,
                needs_verification=False,
                ineligible=False,
            )

            # Convert traces into ConstraintDecision entries
            for trace in eval_result.traces:
                if trace.attribute is None:
                    # Group or constant node — skip for per-constraint decisions
                    continue
                status = self._verdict_to_status(trace.verdict)
                decision = ConstraintDecision(
                    constraint_field=trace.attribute or "",
                    constraint_operator=trace.operator or "",
                    constraint_value=trace.value,
                    status=status,
                    reason_code=trace.reason_code,
                    evidence_fact_ids=trace.fact_ids,
                    rationale=self._rationale(trace),
                )
                item_elig.decisions.append(decision)

                if status == "PASS":
                    item_elig.passed_count += 1
                elif status == "FAIL":
                    item_elig.failed_count += 1
                else:  # UNKNOWN
                    item_elig.unknown_count += 1

            # Classify strictly from the root AST 3-valued verdict so OR and NOT
            # branches do not misclassify satisfied disjunctions/exclusions as failures.
            if eval_result.verdict == "CONTRADICTION":
                item_elig.ineligible = True
                item_elig.eligible = False
                result.ineligible.append(item_elig)
            elif eval_result.verdict == "UNKNOWN":
                item_elig.needs_verification = True
                item_elig.eligible = False
                result.needs_verification.append(item_elig)
            else:
                item_elig.eligible = True
                result.eligible.append(item_elig)

        return result

    def evaluate_requirements(
        self,
        items: list[dict[str, Any]],
        requirements: list[Requirement],
    ) -> EligibilityGateResult:
        """
        Evaluate items against existing Requirement contracts (legacy interface).

        Converts Requirements to a FilterAST internally, then delegates to evaluate().
        """
        if not requirements:
            # No constraints → all items are trivially eligible
            result = EligibilityGateResult()
            for item in items:
                item_elig = ItemEligibility(
                    item_id=str(item.get("itemId") or item.get("id") or "unknown"),
                    item=item,
                    eligible=True,
                    needs_verification=False,
                    ineligible=False,
                )
                result.eligible.append(item_elig)
            return result

        # Build AND group from all requirements
        nodes = []
        for req in requirements:
            op = ComparisonOperator(req.operator) if req.operator in {o.value for o in ComparisonOperator} else ComparisonOperator.EQ
            nodes.append(
                condition(
                    attribute=req.field,
                    operator=op,
                    value=req.value,
                    unit=req.unit,
                    strength=req.strength,
                    origin=req.origin,
                    source_text=req.source_text,
                )
            )
        ast = FilterAST(root=and_(*nodes))
        return self.evaluate(items, ast)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _verdict_to_status(verdict: str) -> str:
        """Map FilterAST 3-valued verdict to eligibility status."""
        return {
            "MATCH": "PASS",
            "CONTRADICTION": "FAIL",
            "UNKNOWN": "UNKNOWN",
        }[verdict]

    @staticmethod
    def _rationale(trace: Any) -> str:
        """Build human-readable rationale from an evaluation trace."""
        attr = trace.attribute or "attribute"
        op = trace.operator or ""
        val = trace.value
        vc = trace.verdict
        rc = trace.reason_code
        if vc == "MATCH":
            return f"{attr} {op} {val}: evidence satisfies constraint ({rc})"
        if vc == "FAIL":
            return f"{attr} {op} {val}: evidence contradicts constraint ({rc})"
        return f"{attr} {op} {val}: evidence insufficient to determine ({rc})"


# Module-level singleton for convenience
eligibility_gate = EligibilityGate()
