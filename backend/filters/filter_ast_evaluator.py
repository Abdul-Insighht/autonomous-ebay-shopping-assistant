"""
Local Filter AST Evaluator (V5 spec Section C6).

Evaluates a validated FilterAST against normalized product evidence using
three-valued logic:

  MATCH       - all evidence satisfies the condition
  CONTRADICTION - evidence directly contradicts the condition
  UNKNOWN     - evidence is missing, stale, conflicting, or incompatible

Key invariants (from AGENTS.md Section 5):
- Missing evidence produces UNKNOWN, not PASS
- Never infer absence from an omitted API field
- Local evaluation must not silently treat unavailable fields as false or true
- API compilation is an optimization; the complete expression is enforced locally
- Normalize compatible units/currencies before comparing
- Handle multi-valued attributes
- Distinguish definite failure from unknown evidence

Builds on the existing three-valued predicate engine in backend/filters/predicates.py
(scalar(), compare(), evaluate()) which already handles unit/currency normalization
and 3-valued verdicts for Requirement / PredicateGroup contracts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from backend.domain.contracts import Fact, PredicateGroup, Requirement
from backend.filters.filter_ast import (
    ComparisonOperator,
    FilterAST,
    FilterConditionNode,
    FilterConstantNode,
    FilterExpr,
    FilterGroupNode,
    LogicalOperator,
    canonical_attribute_name,
    to_requirement,
)
from backend.filters.predicates import evaluate as _predicates_evaluate
from backend.filters.predicates import listing_facts


@dataclass
class EvalTrace:
    """Per-condition evaluation trace for transparency and debugging."""

    node_path: str
    attribute: Optional[str]
    operator: Optional[str]
    value: Optional[Any]
    verdict: str  # MATCH | CONTRADICTION | UNKNOWN
    reason_code: str
    fact_ids: tuple[str, ...] = ()
    attribute_state: str = "NOT_SUPPLIED"  # VERIFIED | CONTRADICTED | NOT_SUPPLIED | NOT_APPLICABLE


@dataclass
class EvalResult:
    """Result of evaluating a FilterAST against a set of facts."""

    verdict: str  # MATCH | CONTRADICTION | UNKNOWN
    traces: list[EvalTrace] = field(default_factory=list)

    @property
    def is_match(self) -> bool:
        return self.verdict == "MATCH"

    @property
    def is_contradiction(self) -> bool:
        return self.verdict == "CONTRADICTION"

    @property
    def is_unknown(self) -> bool:
        return self.verdict == "UNKNOWN"


class FilterASTEvaluator:
    """Evaluates a FilterAST against listing evidence with 3-valued logic."""

    def __init__(self, now: Optional[datetime] = None) -> None:
        self.now = now or datetime.now(timezone.utc)

    # ------------------------------------------------------------------
    # Public entry point: evaluate a FilterAST against one item
    # ------------------------------------------------------------------

    def evaluate(self, ast: FilterAST, item: dict[str, Any]) -> EvalResult:
        """Evaluate the complete AST against one listing item.

        Returns an EvalResult with the overall verdict and per-condition traces.
        """
        facts = listing_facts(item)
        traces: list[EvalTrace] = []
        verdict = self._eval_node(ast.root, facts, path="root", traces=traces)

        return EvalResult(verdict=verdict, traces=traces)

    def evaluate_many(
        self, ast: FilterAST, items: list[dict[str, Any]]
    ) -> list[tuple[dict[str, Any], EvalResult]]:
        """Evaluate the AST against many items, returning (item, result) pairs."""
        return [(item, self.evaluate(ast, item)) for item in items]

    # ------------------------------------------------------------------
    # Recursive evaluation
    # ------------------------------------------------------------------

    def _eval_node(
        self,
        expr: FilterExpr,
        facts: tuple[Fact, ...],
        *,
        path: str,
        traces: list[EvalTrace],
    ) -> str:
        """Return the 3-valued verdict for a node, appending traces."""
        if isinstance(expr, FilterConditionNode):
            return self._eval_condition(expr, facts, path=path, traces=traces)

        if isinstance(expr, FilterGroupNode):
            return self._eval_group(expr, facts, path=path, traces=traces)

        if isinstance(expr, FilterConstantNode):
            verdict = "MATCH" if expr.value else "CONTRADICTION"
            traces.append(
                EvalTrace(
                    node_path=path,
                    attribute=None,
                    operator=None,
                    value=None,
                    verdict=verdict,
                    reason_code="CONSTANT_TRUE" if expr.value else "CONSTANT_FALSE",
                )
            )
            return verdict

        raise ValueError(f"Unknown filter node type: {type(expr)}")

    def _eval_condition(
        self,
        node: FilterConditionNode,
        facts: tuple[Fact, ...],
        *,
        path: str,
        traces: list[EvalTrace],
    ) -> str:
        """Evaluate a leaf CONDITION against facts using 3-valued logic.

        Operators supported by the legacy Requirement contract (eq, neq, lt, lte,
        gt, gte, in, not_in, between) delegate to predicates.evaluate().
        AST-native operators (contains, not_contains, exists, not_exists) are
        evaluated directly against facts.
        """
        c = node.condition
        _NATIVE_OPS = {
            ComparisonOperator.CONTAINS,
            ComparisonOperator.NOT_CONTAINS,
            ComparisonOperator.EXISTS,
            ComparisonOperator.NOT_EXISTS,
        }

        if c.operator in _NATIVE_OPS:
            verdict, reason_code, fact_ids = self._eval_native_op(c, facts)
        else:
            # Align alias-equivalent listing facts (e.g. 'RAM Size' -> 'ram', 'Panel Type' -> 'panel')
            # and clean trailing descriptor tokens when evaluating numeric unit constraints
            target_canon = canonical_attribute_name(c.attribute)
            is_num_target = isinstance(c.value, (int, float)) or (
                isinstance(c.value, (list, tuple)) and all(isinstance(v, (int, float)) for v in c.value)
            )
            aligned_facts: list[Fact] = []
            norm_req_value = c.value
            if target_canon == "resolution" and isinstance(c.value, str):
                _exp_res_low = c.value.strip().lower()
                if any(k in _exp_res_low for k in ("8k", "4320", "7680")):
                    norm_req_value = "4320p"
                elif any(k in _exp_res_low for k in ("4k", "3840", "2160", "uhd")):
                    norm_req_value = "2160p"
                elif any(k in _exp_res_low for k in ("1440", "qhd", "wqhd", "2k")):
                    norm_req_value = "1440p"
                elif any(k in _exp_res_low for k in ("1080", "1920", "fhd", "full hd")):
                    norm_req_value = "1080p"
                elif any(k in _exp_res_low for k in ("720", "1280")):
                    norm_req_value = "720p"

            _NOT_APPLICABLE_VALUES = {"does not apply", "not applicable", "n/a", "na", "none"}
            has_na_Sentinel = False
            is_range_op = c.operator in {
                ComparisonOperator.LT,
                ComparisonOperator.LTE,
                ComparisonOperator.GT,
                ComparisonOperator.GTE,
                ComparisonOperator.BETWEEN,
            }
            for f in facts:
                f_canon = canonical_attribute_name(f.field)
                matches_alias = (
                    f.field.casefold() == c.attribute.casefold()
                    or f_canon == target_canon
                    or (target_canon == "size" and ("size" in f.field.casefold() or f_canon == "size"))
                    or (target_canon == "finish" and f_canon in {"finish", "color", "wood_tone"})
                )
                if not matches_alias:
                    aligned_facts.append(f)
                    continue
                new_val = f.value
                if isinstance(new_val, str) and new_val.strip().lower() in _NOT_APPLICABLE_VALUES:
                    has_na_Sentinel = True
                    continue
                if ((is_num_target and c.unit) or is_range_op) and isinstance(new_val, str):
                    m_q = re.match(
                        r"^\s*(-?\d+(?:\.\d+)?)\s*(gb|tb|mb|gib|tib|mib|hz|khz|mhz|ghz|w|watt|watts|mm|cm|m|ft|feet|inches|inch|in|\"|cu\s*ft|lbs?|oz|kg|g)\b",
                        new_val,
                        re.IGNORECASE,
                    )
                    if m_q:
                        unit_tok = "in" if m_q.group(2) == '"' else m_q.group(2)
                        new_val = f"{m_q.group(1)} {unit_tok}"
                elif isinstance(new_val, str) and isinstance(c.value, str) and c.unit is None:
                    actual_low = new_val.strip().lower()
                    exp_low = c.value.strip().lower()
                    if target_canon == "resolution":
                        if any(k in actual_low for k in ("8k", "4320", "7680")):
                            new_val = "4320p"
                        elif any(k in actual_low for k in ("4k", "3840", "2160", "uhd")):
                            new_val = "2160p"
                        elif any(k in actual_low for k in ("1440", "qhd", "wqhd", "2k")):
                            new_val = "1440p"
                        elif any(k in actual_low for k in ("1080", "1920", "fhd", "full hd")):
                            new_val = "1080p"
                        elif any(k in actual_low for k in ("720", "1280")):
                            new_val = "720p"
                    elif target_canon == "condition":
                        if exp_low == "refurbished" and "refurb" in actual_low:
                            new_val = c.value
                        elif exp_low == "damaged" and any(k in actual_low for k in ("damaged", "for parts", "not working")):
                            new_val = c.value
                        elif exp_low == "new" and actual_low in {"brand new", "new (other)", "new with tags", "new with box", "new without tags"}:
                            new_val = c.value
                    elif (
                        c.operator == ComparisonOperator.EQ
                        and exp_low
                        and actual_low != exp_low
                        and len(exp_low) >= 2
                    ):
                        # Qualified marketplace descriptor matching (e.g. "NVIDIA GeForce RTX 4060" matches "RTX 4060")
                        # while guarding negative prefixes ("semi-metallic" != "metallic") and higher tiers ("4060 ti" != "4060").
                        m_sub = re.search(rf"(?<!\w){re.escape(exp_low)}(?!\w)", actual_low)
                        if m_sub:
                            prefix = actual_low[: m_sub.start()]
                            suffix = actual_low[m_sub.end() :].strip()
                            has_neg_prefix = bool(re.search(r"(?:non|not|no|semi|anti)[-\s]*$", prefix))
                            has_tier_suffix = bool(re.match(r"^(?:ti|super|xt|xtx|pro|max|ultra|plus|mini)\b", suffix))
                            if not has_neg_prefix and not has_tier_suffix:
                                new_val = c.value
                if f.field != c.attribute or new_val != f.value:
                    aligned_facts.append(f.model_copy(update={"field": c.attribute, "value": new_val}))
                else:
                    aligned_facts.append(f)

            req = Requirement(
                requirement_id=c.attribute + ":" + path,
                field=c.attribute,
                operator=c.operator.value,
                value=norm_req_value,
                unit=c.unit,
                system=None,
                qualifier=None,
                strength=c.strength,
                origin=c.origin,
                source_text=c.source_text or "",
                source_span=None,
            )
            result = _predicates_evaluate(req, tuple(aligned_facts), now=self.now)
            verdict = result["verdict"] if isinstance(result, dict) else "UNKNOWN"
            fact_ids = tuple(result.get("fact_ids", ())) if isinstance(result, dict) else ()
            reason_code = (
                result.get("reason_code", "PREDICATE_EVALUATED") if isinstance(result, dict) else "UNKNOWN"
            )
            if verdict == "UNKNOWN" and c.operator in (ComparisonOperator.EQ, ComparisonOperator.LTE, ComparisonOperator.GTE):
                title_fact = next((f for f in facts if f.field == "keyword" and f.source == "seller_title"), None)
                if title_fact and isinstance(title_fact.value, str):
                    t_val = title_fact.value
                    if isinstance(c.value, str):
                        v_str = c.value.strip()
                        if len(v_str) >= 2 and re.search(r"(?<!\w)" + re.escape(v_str) + r"(?!\w)", t_val, re.IGNORECASE):
                            verdict = "MATCH"
                            reason_code = "AFFIRMED_IN_SELLER_TITLE"
                            fact_ids = (title_fact.fact_id,)
                    elif isinstance(c.value, (int, float)):
                        u_str = (c.unit or "").strip()
                        num_str = str(int(c.value) if int(c.value) == c.value else c.value)
                        pattern = rf"(?<!\w){num_str}\s*{re.escape(u_str)}(?!\w)" if u_str else rf"(?<!\w){num_str}(?!\w)"
                        if re.search(pattern, t_val, re.IGNORECASE):
                            verdict = "MATCH"
                            reason_code = "AFFIRMED_IN_SELLER_TITLE"
                            fact_ids = (title_fact.fact_id,)
            if verdict == "UNKNOWN" and has_na_Sentinel and not fact_ids:
                reason_code = "ATTRIBUTE_NOT_APPLICABLE"

        attr_state = (
            "VERIFIED" if verdict == "MATCH"
            else "CONTRADICTED" if verdict == "CONTRADICTION"
            else "NOT_APPLICABLE" if reason_code == "ATTRIBUTE_NOT_APPLICABLE"
            else "NOT_SUPPLIED"
        )

        traces.append(
            EvalTrace(
                node_path=path,
                attribute=c.attribute,
                operator=c.operator.value,
                value=c.value,
                verdict=verdict,
                reason_code=reason_code,
                fact_ids=fact_ids,
                attribute_state=attr_state,
            )
        )

        return verdict

    def _eval_native_op(
        self,
        c: Any,
        facts: tuple[Fact, ...],
    ) -> tuple[str, str, tuple[str, ...]]:
        """Evaluate AST-native operators (contains, not_contains, exists, not_exists)."""
        now = self.now
        target_canon = canonical_attribute_name(c.attribute)
        # Collect eligible facts for this attribute (non-offline, not expired)
        eligible = [
            f for f in facts
            if (
                f.field.lower() == c.attribute.lower()
                or canonical_attribute_name(f.field) == target_canon
                or (target_canon == "finish" and canonical_attribute_name(f.field) in {"finish", "color", "wood_tone"})
            )
            and f.source != "offline"
            and (f.expires_at is None or f.expires_at.replace(tzinfo=f.expires_at.tzinfo or timezone.utc) > now)
        ]
        fact_ids = tuple(f.fact_id for f in eligible)

        if c.operator == ComparisonOperator.EXISTS:
            if eligible:
                return "MATCH", "ATTRIBUTE_PRESENT", fact_ids
            return "UNKNOWN", "ATTRIBUTE_MISSING", ()

        if c.operator == ComparisonOperator.NOT_EXISTS:
            if eligible:
                return "CONTRADICTION", "ATTRIBUTE_PRESENT_BUT_EXCLUDED", fact_ids
            return "MATCH", "ATTRIBUTE_ABSENT", ()

        # CONTAINS / NOT_CONTAINS: string substring match on fact values
        expected = str(c.value).casefold()
        outcomes = []
        for fact in eligible:
            values = fact.value if isinstance(fact.value, (list, tuple)) else [fact.value]
            for v in values:
                if v is None:
                    continue
                outcomes.append(expected in str(v).casefold())

        if c.operator == ComparisonOperator.CONTAINS:
            if True in outcomes:
                return "MATCH", "CONTAINS_VALUE_MATCHED", fact_ids
            if not outcomes:
                return "UNKNOWN", "NO_VALUES_TO_CHECK", ()
            return "CONTRADICTION", "CONTAINS_VALUE_NOT_FOUND", fact_ids

        # NOT_CONTAINS: any observed value containing the excluded term contradicts the filter
        if True in outcomes:
            return "CONTRADICTION", "NOT_CONTAINS_VALUE_FOUND", fact_ids
        if not outcomes:
            return "UNKNOWN", "NO_VALUES_TO_CHECK", ()
        return "MATCH", "NOT_CONTAINS_VALUE_EXCLUDED", fact_ids

    def _eval_group(
        self,
        node: FilterGroupNode,
        facts: tuple[Fact, ...],
        *,
        path: str,
        traces: list[EvalTrace],
    ) -> str:
        """Evaluate a logical GROUP (AND / OR / NOT) against facts."""
        op = node.group.operator
        children = node.group.children

        if op == LogicalOperator.NOT:
            # NOT: invert the single child's verdict
            child_verdict = self._eval_node(children[0], facts, path=f"{path}[0]", traces=traces)
            inverted = {
                "MATCH": "CONTRADICTION",
                "CONTRADICTION": "MATCH",
                "UNKNOWN": "UNKNOWN",
            }[child_verdict]
            traces.append(
                EvalTrace(
                    node_path=path,
                    attribute=None,
                    operator="NOT",
                    value=None,
                    verdict=inverted,
                    reason_code=f"NOT_{child_verdict}",
                )
            )
            return inverted

        # AND / OR: evaluate all children
        child_verdicts = []
        for i, child in enumerate(children):
            child_v = self._eval_node(child, facts, path=f"{path}[{i}]", traces=traces)
            child_verdicts.append(child_v)

        has_match = "MATCH" in child_verdicts
        has_contradiction = "CONTRADICTION" in child_verdicts
        has_unknown = "UNKNOWN" in child_verdicts

        if op == LogicalOperator.AND:
            # AND: CONTRADICTION if any child contradicts, UNKNOWN if any unknown (and no contradiction),
            # MATCH only if all match
            if has_contradiction:
                verdict = "CONTRADICTION"
            elif has_unknown:
                verdict = "UNKNOWN"
            else:
                verdict = "MATCH"
            reason = f"AND_{verdict}"

        else:  # OR
            # OR: MATCH if any child matches, CONTRADICTION if all contradict,
            # UNKNOWN otherwise (some unknown, none match)
            if has_match:
                verdict = "MATCH"
            elif has_contradiction and not has_unknown:
                verdict = "CONTRADICTION"
            else:
                verdict = "UNKNOWN"
            reason = f"OR_{verdict}"

        traces.append(
            EvalTrace(
                node_path=path,
                attribute=None,
                operator=op.value,
                value=None,
                verdict=verdict,
                reason_code=reason,
            )
        )

        return verdict

    # ------------------------------------------------------------------
    # Convenience: evaluate against requirements (existing contract)
    # ------------------------------------------------------------------

    def evaluate_requirements(
        self, requirements: list[Requirement | PredicateGroup], item: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Evaluate existing Requirement / PredicateGroup contracts against one item.

        Delegates to predicates.evaluate_listing for compatibility.
        """
        from backend.filters.predicates import evaluate_listing

        return evaluate_listing(item, requirements)
