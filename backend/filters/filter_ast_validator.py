"""
Filter AST Validator (V5 spec Section C3).

Validates:
- AST shape and node limits
- Attribute resolution (non-empty, known field pattern)
- Operator / type compatibility
- Value types and cardinality
- Units and conversion availability
- Currency and marketplace context
- Allowed values when authoritative metadata exists
- Malformed or contradictory ranges
- Nesting depth and expression complexity
- Missing or ambiguous attributes

Never silently discards invalid conditions. Returns structured validation
errors listing every problem found.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from backend.filters.capability_registry import CapabilityRegistry, ConstraintCapability
from backend.filters.filter_ast import (
    ComparisonOperator,
    FilterAST,
    FilterConditionNode,
    FilterConstantNode,
    FilterExpr,
    FilterGroupNode,
    FilterExprType,
    LogicalOperator,
    _LIST_OPERATORS,
    _NO_VALUE_OPERATORS,
    _NUMERIC_OPERATORS,
    _VALUE_OPERATORS,
)

# Default limits (can be overridden per validation call)
MAX_DEPTH = 10
MAX_NODES = 200
MAX_CHILDREN = 10


@dataclass
class ValidationError:
    """A single structured validation error."""

    node_path: str  # e.g. "root.group[0].condition"
    code: str  # e.g. "EMPTY_ATTRIBUTE", "UNSUPPORTED_OPERATOR", "VALUE_TYPE_MISMATCH"
    message: str
    severity: str = "error"  # error | warning


@dataclass
class ValidationResult:
    """Result of validating a FilterAST."""

    valid: bool
    errors: list[ValidationError] = field(default_factory=list)
    warnings: list[ValidationError] = field(default_factory=list)
    node_count: int = 0
    max_depth: int = 0

    @property
    def error_count(self) -> int:
        return len(self.errors)


class FilterASTValidator:
    """Validates a FilterAST for structural and semantic correctness."""

    def __init__(
        self,
        *,
        max_depth: int = MAX_DEPTH,
        max_nodes: int = MAX_NODES,
        max_children: int = MAX_CHILDREN,
        category_aspects: Optional[list[str]] = None,
        marketplace: Optional[str] = None,
        currency: Optional[str] = None,
    ) -> None:
        self.max_depth = max_depth
        self.max_nodes = max_nodes
        self.max_children = max_children
        self.category_aspects = category_aspects or []
        self.marketplace = marketplace
        self.currency = currency

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def validate(self, ast: FilterAST) -> ValidationResult:
        """Validate a FilterAST and return structured errors/warnings."""
        errors: list[ValidationError] = []
        warnings: list[ValidationError] = []
        node_count = [0]
        max_depth_seen = [0]

        self._walk(
            ast.root,
            path="root",
            depth=1,
            errors=errors,
            warnings=warnings,
            node_count=node_count,
            max_depth_seen=max_depth_seen,
        )

        if node_count[0] > self.max_nodes:
            errors.append(
                ValidationError(
                    node_path="root",
                    code="NODE_LIMIT_EXCEEDED",
                    message=f"AST contains {node_count[0]} nodes, maximum allowed is {self.max_nodes}",
                )
            )

        if max_depth_seen[0] > self.max_depth:
            errors.append(
                ValidationError(
                    node_path="root",
                    code="DEPTH_LIMIT_EXCEEDED",
                    message=f"AST nesting depth is {max_depth_seen[0]}, maximum allowed is {self.max_depth}",
                )
            )

        return ValidationResult(
            valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
            node_count=node_count[0],
            max_depth=max_depth_seen[0],
        )

    # ------------------------------------------------------------------
    # Recursive walk
    # ------------------------------------------------------------------

    def _walk(
        self,
        expr: FilterExpr,
        *,
        path: str,
        depth: int,
        errors: list[ValidationError],
        warnings: list[ValidationError],
        node_count: list[int],
        max_depth_seen: list[int],
    ) -> None:
        node_count[0] += 1
        max_depth_seen[0] = max(max_depth_seen[0], depth)

        if depth > self.max_depth:
            errors.append(
                ValidationError(
                    node_path=path,
                    code="DEPTH_EXCEEDED",
                    message=f"Nesting depth {depth} exceeds maximum {self.max_depth}",
                )
            )
            return

        if node_count[0] > self.max_nodes:
            errors.append(
                ValidationError(
                    node_path=path,
                    code="NODE_LIMIT_EXCEEDED",
                    message=f"Node count {node_count[0]} exceeds maximum {self.max_nodes}",
                )
            )
            return

        if isinstance(expr, FilterConditionNode):
            self._validate_condition(expr, path=path, errors=errors, warnings=warnings)
        elif isinstance(expr, FilterGroupNode):
            children = expr.group.children
            if len(children) > self.max_children:
                errors.append(
                    ValidationError(
                        node_path=path,
                        code="TOO_MANY_CHILDREN",
                        message=f"Group has {len(children)} children, maximum is {self.max_children}",
                    )
                )
            for i, child in enumerate(children):
                self._walk(
                    child,
                    path=f"{path}[{i}]",
                    depth=depth + 1,
                    errors=errors,
                    warnings=warnings,
                    node_count=node_count,
                    max_depth_seen=max_depth_seen,
                )
        elif isinstance(expr, FilterConstantNode):
            # Constants are always valid
            pass

    # ------------------------------------------------------------------
    # Condition validation
    # ------------------------------------------------------------------

    def _validate_condition(
        self,
        node: FilterConditionNode,
        *,
        path: str,
        errors: list[ValidationError],
        warnings: list[ValidationError],
    ) -> None:
        c = node.condition

        # Attribute must be non-empty and meaningful
        attr = c.attribute.strip()
        if not attr:
            errors.append(
                ValidationError(node_path=path, code="EMPTY_ATTRIBUTE", message="Condition attribute must not be empty")
            )
            return

        # Reject attributes that look like values rather than field names
        if attr.lower() in {"true", "false", "null", "none", "and", "or", "not"}:
            errors.append(
                ValidationError(
                    node_path=path,
                    code="RESERVED_ATTRIBUTE",
                    message=f"Attribute '{attr}' is a reserved keyword",
                )
            )

        # Operator / type compatibility
        op = c.operator

        # EXISTS / NOT_EXISTS must not have a value
        if op in {ComparisonOperator.EXISTS, ComparisonOperator.NOT_EXISTS}:
            if c.value is not None:
                errors.append(
                    ValidationError(
                        node_path=path,
                        code="VALUE_NOT_ALLOWED",
                        message=f"{op.value} operator must not have a value",
                    )
                )
            return

        # All other operators require a value
        if c.value is None:
            errors.append(
                ValidationError(
                    node_path=path,
                    code="MISSING_VALUE",
                    message=f"{op.value} operator requires a value",
                )
            )
            return

        # List operators require list operands
        if op in {ComparisonOperator.BETWEEN, ComparisonOperator.IN, ComparisonOperator.NOT_IN}:
            if not isinstance(c.value, (list, tuple)):
                errors.append(
                    ValidationError(
                        node_path=path,
                        code="VALUE_TYPE_MISMATCH",
                        message=f"{op.value} requires a list/tuple operand, got {type(c.value).__name__}",
                    )
                )
            if op == ComparisonOperator.BETWEEN and len(c.value) != 2:  # type: ignore[arg-type]
                errors.append(
                    ValidationError(
                        node_path=path,
                        code="RANGE_CARDINALITY",
                        message="BETWEEN requires exactly two endpoints",
                    )
                )
            return

        # Numeric operators should have numeric values
        if op in _NUMERIC_OPERATORS and op != ComparisonOperator.BETWEEN:
            if not isinstance(c.value, (int, float)) and not self._is_numeric_string(c.value):
                warnings.append(
                    ValidationError(
                        node_path=path,
                        code="NON_NUMERIC_VALUE",
                        message=f"{op.value} with non-numeric value '{c.value}' may not match as expected",
                        severity="warning",
                    )
                )

        # Unit / currency validation
        if c.unit:
            self._validate_unit(c.unit, path=path, errors=errors, warnings=warnings)

        # Allowed values from capability registry
        self._validate_allowed_values(c, path=path, errors=errors, warnings=warnings)

    # ------------------------------------------------------------------
    # Helper validations
    # ------------------------------------------------------------------

    def _validate_unit(
        self,
        unit: str,
        *,
        path: str,
        errors: list[ValidationError],
        warnings: list[ValidationError],
    ) -> None:
        from backend.filters.predicates import UNITS, CURRENCIES

        u_clean = unit.strip().lower()
        if u_clean in CURRENCIES:
            # Currency context check
            if self.currency and CURRENCIES[u_clean] != self.currency:
                warnings.append(
                    ValidationError(
                        node_path=path,
                        code="CURRENCY_MISMATCH",
                        message=f"Unit currency '{CURRENCIES[u_clean]}' differs from marketplace currency '{self.currency}'",
                        severity="warning",
                    )
                )
            return
        if u_clean in UNITS:
            return
        warnings.append(
            ValidationError(
                node_path=path,
                code="UNKNOWN_UNIT",
                message=f"Unit '{unit}' is not recognized; comparisons may fail",
                severity="warning",
            )
        )

    def _validate_allowed_values(
        self,
        c: Any,
        *,
        path: str,
        errors: list[ValidationError],
        warnings: list[ValidationError],
    ) -> None:
        """Check condition value against capability registry allowed values (e.g. condition codes)."""
        attr_norm = c.attribute.strip().lower()
        if attr_norm == "condition" and c.operator == ComparisonOperator.EQ:
            cid = CapabilityRegistry.get_condition_id(str(c.value))
            if not cid:
                warnings.append(
                    ValidationError(
                        node_path=path,
                        code="UNKNOWN_CONDITION",
                        message=f"Condition value '{c.value}' is not a recognized eBay condition",
                        severity="warning",
                    )
                )

    def _is_numeric_string(self, value: Any) -> bool:
        if isinstance(value, (int, float)):
            return True
        if isinstance(value, str):
            try:
                float(value)
                return True
            except (ValueError, TypeError):
                return False
        return False

    # ------------------------------------------------------------------
    # Cross-node checks
    # ------------------------------------------------------------------

    def validate_contradictions(self, ast: FilterAST) -> list[ValidationError]:
        """Check for obviously contradictory conditions (same attribute, conflicting values)."""
        contradictions: list[ValidationError] = []
        seen: dict[str, list[tuple[str, Any, str]]] = {}  # attribute -> [(operator, value, path)]

        def _collect(expr: FilterExpr, path: str) -> None:
            if isinstance(expr, FilterConditionNode):
                c = expr.condition
                attr = c.attribute.strip().lower()
                seen.setdefault(attr, []).append((c.operator.value, c.value, path))
            elif isinstance(expr, FilterGroupNode):
                for i, child in enumerate(expr.group.children):
                    _collect(child, f"{path}[{i}]")

        _collect(ast.root, "root")

        for attr, entries in seen.items():
            for i in range(len(entries)):
                for j in range(i + 1, len(entries)):
                    op1, val1, path1 = entries[i]
                    op2, val2, path2 = entries[j]
                    if self._values_conflict(op1, val1, op2, val2):
                        contradictions.append(
                            ValidationError(
                                node_path=f"{path1} <-> {path2}",
                                code="CONTRADICTORY_CONDITIONS",
                                message=f"Conflicting conditions on '{attr}': {op1} {val1} vs {op2} {val2}",
                            )
                        )

        return contradictions

    def _values_conflict(self, op1: str, val1: Any, op2: str, val2: Any) -> bool:
        """Heuristic: two conditions on the same attribute directly conflict."""
        # EQ vs NEQ with same value
        if op1 == "eq" and op2 == "neq" and val1 == val2:
            return True
        if op1 == "neq" and op2 == "eq" and val1 == val2:
            return True
        # EQ vs EQ with different values
        if op1 == "eq" and op2 == "eq" and val1 != val2:
            return True
        # GT vs LT with crossed bounds
        if op1 == "gt" and op2 == "lt" and isinstance(val1, (int, float)) and isinstance(val2, (int, float)):
            if val1 >= val2:
                return True
        if op1 == "lt" and op2 == "gt" and isinstance(val1, (int, float)) and isinstance(val2, (int, float)):
            if val1 <= val2:
                return True
        return False
