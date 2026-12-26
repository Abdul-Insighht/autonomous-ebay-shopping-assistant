"""
Universal, category-independent Filter AST.

Provides a typed, generic expression tree for shopping constraints that is
independent of any provider-specific API syntax. The AST can be:

1. Constructed from natural-language interpretation (constraint_parser)
2. Validated (filter_ast_validator)
3. Evaluated locally against listing evidence with 3-valued logic (filter_ast_evaluator)
4. Compiled to eBay Browse API filter strings (API compiler - separate module)
5. Compiled to/from the existing Requirement / PredicateGroup contracts

Design follows V5 spec Section C (Universal advanced filter engine):
- C1: Internal representation (typed AST, category-independent)
- C2: Operations (EQ, NEQ, GT, GTE, LT, LTE, BETWEEN, IN, NOT_IN, CONTAINS,
      NOT_CONTAINS, EXISTS, NOT_EXISTS, AND, OR, NOT)
- C6: Local evaluator (three-valued semantics: MATCH / CONTRADICTION / UNKNOWN)
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, Optional, Union
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FilterExprType(str, Enum):
    """AST node types."""

    CONDITION = "condition"  # Leaf: attribute OP value
    GROUP = "group"          # Internal: AND / OR / NOT over children
    TRUE = "true"            # Constant true
    FALSE = "false"          # Constant false


class LogicalOperator(str, Enum):
    """Logical operators for GROUP nodes."""

    AND = "AND"
    OR = "OR"
    NOT = "NOT"


class ComparisonOperator(str, Enum):
    """Comparison operators for CONDITION nodes.

    C2: Supported where valid for the attribute type.
    Reject unsupported operator/type combinations explicitly.
    """

    EQ = "eq"
    NEQ = "neq"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    BETWEEN = "between"
    IN = "in"
    NOT_IN = "not_in"
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    EXISTS = "exists"
    NOT_EXISTS = "not_exists"


# Comparison operators that require a value operand (not EXISTS/NOT_EXISTS)
_VALUE_OPERATORS = {
    ComparisonOperator.EQ,
    ComparisonOperator.NEQ,
    ComparisonOperator.GT,
    ComparisonOperator.GTE,
    ComparisonOperator.LT,
    ComparisonOperator.LTE,
    ComparisonOperator.BETWEEN,
    ComparisonOperator.IN,
    ComparisonOperator.NOT_IN,
    ComparisonOperator.CONTAINS,
    ComparisonOperator.NOT_CONTAINS,
}

# Comparison operators that do NOT require a value operand
_NO_VALUE_OPERATORS = {
    ComparisonOperator.EXISTS,
    ComparisonOperator.NOT_EXISTS,
}

# Range/multi-value operators requiring list operands
_LIST_OPERATORS = {
    ComparisonOperator.BETWEEN,
    ComparisonOperator.IN,
    ComparisonOperator.NOT_IN,
}

# Numeric comparison operators
_NUMERIC_OPERATORS = {
    ComparisonOperator.GT,
    ComparisonOperator.GTE,
    ComparisonOperator.LT,
    ComparisonOperator.LTE,
    ComparisonOperator.BETWEEN,
}


class FilterCondition(BaseModel):
    """Leaf condition: attribute OP value [unit]."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    attribute: str = Field(min_length=1, description="Product attribute name (category-independent)")
    operator: ComparisonOperator
    value: Optional[Any] = Field(default=None, description="Comparison value or list of values")
    unit: Optional[str] = Field(default=None, description="Unit of measure (e.g. GB, USD, inch)")
    strength: str = Field(default="hard", description="hard = mandatory, soft = preference")
    origin: str = Field(default="explicit", description="explicit = user stated, inferred = derived")
    source_text: Optional[str] = Field(default=None, description="Original user wording")
    source_turn: Optional[str] = Field(default=None, description="Turn identifier where expressed")

    @model_validator(mode="after")
    def _validate_operand(self) -> "FilterCondition":
        op = self.operator
        if op in _NO_VALUE_OPERATORS:
            if self.value is not None:
                raise ValueError(f"{op} operator must not have a value")
        elif op in _VALUE_OPERATORS:
            if self.value is None:
                raise ValueError(f"{op} operator requires a value")
            if op in _LIST_OPERATORS and not isinstance(self.value, (list, tuple)):
                raise ValueError(f"{op} requires a list/tuple operand")
            if op == ComparisonOperator.BETWEEN and len(self.value) != 2:  # type: ignore[arg-type]
                raise ValueError("BETWEEN requires exactly two endpoints")
        if self.origin == "inferred" and self.strength == "hard":
            raise ValueError("Inferred advice cannot silently become a hard requirement")
        return self


class FilterGroup(BaseModel):
    """Internal logical group: AND / OR / NOT over child expressions."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    operator: LogicalOperator
    children: tuple["FilterExpr", ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_children(self) -> "FilterGroup":
        if self.operator == LogicalOperator.NOT and len(self.children) != 1:
            raise ValueError("NOT requires exactly one child")
        if self.operator in {LogicalOperator.AND, LogicalOperator.OR} and len(self.children) < 2:
            raise ValueError(f"{self.operator} requires at least two children")
        return self


# Forward reference resolution
FilterExpr = Union["FilterConditionNode", "FilterGroupNode", "FilterConstantNode"]


class FilterConditionNode(BaseModel):
    """Wrapper: CONDITION node."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    type: FilterExprType = FilterExprType.CONDITION
    condition: FilterCondition


class FilterGroupNode(BaseModel):
    """Wrapper: GROUP node."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    type: FilterExprType = FilterExprType.GROUP
    group: FilterGroup


class FilterConstantNode(BaseModel):
    """Wrapper: TRUE / FALSE constant node."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    type: FilterExprType
    value: bool

    @model_validator(mode="after")
    def _validate_type(self) -> "FilterConstantNode":
        if self.type not in {FilterExprType.TRUE, FilterExprType.FALSE}:
            raise ValueError("Constant node type must be TRUE or FALSE")
        if self.type == FilterExprType.TRUE and self.value is not True:
            raise ValueError("TRUE node must have value=True")
        if self.type == FilterExprType.FALSE and self.value is not False:
            raise ValueError("FALSE node must have value=False")
        return self


# Rebuild Union with concrete types
FilterExpr = Union[FilterConditionNode, FilterGroupNode, FilterConstantNode]


class FilterAST(BaseModel):
    """Top-level filter expression with metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    root: FilterExpr
    schema_version: int = 1
    expression_id: str = Field(default_factory=lambda: uuid4().hex)
    description: Optional[str] = Field(default=None, description="Human-readable summary")


# ---------------------------------------------------------------------------
# Factory constructors
# ---------------------------------------------------------------------------


def condition(
    attribute: str,
    operator: Union[ComparisonOperator, str],
    value: Optional[Any] = None,
    unit: Optional[str] = None,
    *,
    strength: str = "hard",
    origin: str = "explicit",
    source_text: Optional[str] = None,
    source_turn: Optional[str] = None,
) -> FilterConditionNode:
    """Build a CONDITION node."""
    op = ComparisonOperator(operator) if isinstance(operator, str) else operator
    return FilterConditionNode(
        type=FilterExprType.CONDITION,
        condition=FilterCondition(
            attribute=attribute,
            operator=op,
            value=value,
            unit=unit,
            strength=strength,
            origin=origin,
            source_text=source_text,
            source_turn=source_turn,
        ),
    )


def group(
    operator: Union[LogicalOperator, str],
    *children: FilterExpr,
) -> FilterGroupNode:
    """Build a GROUP node (AND / OR / NOT)."""
    op = LogicalOperator(operator) if isinstance(operator, str) else operator
    return FilterGroupNode(
        type=FilterExprType.GROUP,
        group=FilterGroup(operator=op, children=tuple(children)),
    )


def constant(value: bool) -> FilterConstantNode:
    """Build a TRUE / FALSE constant node."""
    return FilterConstantNode(
        type=FilterExprType.TRUE if value else FilterExprType.FALSE,
        value=value,
    )


def and_(*children: FilterExpr) -> FilterGroupNode:
    """Build an AND group."""
    return group(LogicalOperator.AND, *children)


def or_(*children: FilterExpr) -> FilterGroupNode:
    """Build an OR group."""
    return group(LogicalOperator.OR, *children)


def not_(child: FilterExpr) -> FilterGroupNode:
    """Build a NOT group."""
    return group(LogicalOperator.NOT, child)


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def to_dict(expr: FilterExpr) -> dict[str, Any]:
    """Serialize a FilterExpr to a plain dict (JSON-friendly)."""
    return expr.model_dump(mode="json")


def from_dict(data: dict[str, Any]) -> FilterExpr:
    """Deserialize a FilterExpr from a plain dict."""
    node_type = data.get("type")
    if node_type == FilterExprType.CONDITION:
        return FilterConditionNode.model_validate(data)
    if node_type == FilterExprType.GROUP:
        return FilterGroupNode.model_validate(data)
    if node_type in {FilterExprType.TRUE, FilterExprType.FALSE}:
        return FilterConstantNode.model_validate(data)
    raise ValueError(f"Unknown filter node type: {node_type}")


def to_requirement(expr: FilterExpr) -> Any:
    """Compile a FilterExpr to the existing Requirement / PredicateGroup contracts.

    Returns a Requirement for leaf conditions, or a PredicateGroup for groups.
    Only single conditions and AND groups map cleanly; OR/NOT produce a
    PredicateGroup with best-effort semantics.
    """
    from backend.domain.contracts import PredicateGroup, Requirement

    if isinstance(expr, FilterConditionNode):
        c = expr.condition
        # Only operators supported by the legacy Requirement contract can be compiled.
        # CONTAINS, NOT_CONTAINS, EXISTS, NOT_EXISTS are AST-native and have no
        # direct Requirement equivalent; callers should evaluate those via the AST
        # evaluator instead of compiling to the legacy contract.
        _REQ_OPERATORS = {"eq", "neq", "lt", "lte", "gt", "gte", "in", "not_in", "between"}
        if c.operator.value not in _REQ_OPERATORS:
            raise ValueError(
                f"Operator '{c.operator.value}' is not supported by the legacy "
                f"Requirement contract. Use FilterASTEvaluator directly."
            )
        req = Requirement(
            requirement_id=uuid4().hex,
            field=c.attribute,
            operator=c.operator.value,
            value=c.value,
            unit=c.unit,
            system=None,
            qualifier=None,
            strength=c.strength,
            origin=c.origin,
            source_text=c.source_text or "",
            source_span=None,
        )
        return req

    if isinstance(expr, FilterGroupNode):
        members = tuple(to_requirement(child) for child in expr.group.children)
        return PredicateGroup(
            operator=expr.group.operator.value,
            members=members,  # type: ignore[arg-type]
        )

    # Constants don't map to Requirement/PredicateGroup
    raise ValueError(f"Cannot compile constant node to Requirement: {expr.type}")


def from_requirement(req: Any) -> FilterExpr:
    """Compile a Requirement / PredicateGroup to a FilterExpr."""
    from backend.domain.contracts import PredicateGroup, Requirement

    if isinstance(req, Requirement):
        op = ComparisonOperator(req.operator) if req.operator in {o.value for o in ComparisonOperator} else ComparisonOperator.EQ
        return condition(
            attribute=req.field,
            operator=op,
            value=req.value,
            unit=req.unit,
            strength=req.strength,
            origin=req.origin,
            source_text=req.source_text,
        )

    if isinstance(req, PredicateGroup):
        op = LogicalOperator(req.operator) if req.operator in {o.value for o in LogicalOperator} else LogicalOperator.AND
        children = tuple(from_requirement(m) for m in req.members)
        return group(op, *children)

    raise ValueError(f"Cannot compile unknown contract type: {type(req)}")


# ---------------------------------------------------------------------------
# Phase 2: Canonical Attribute Normalization, Natural-Language & Boolean
# AST Parser, Multi-Turn Merge/Remove Operations, and Browse Pushdown Plan
# ---------------------------------------------------------------------------

_ATTR_CANONICAL_MAP: dict[str, str] = {
    "budget": "price",
    "cost": "price",
    "price": "price",
    "price_max": "price",
    "price_min": "price",
    "ram": "ram",
    "ramsize": "ram",
    "totalram": "ram",
    "memory": "ram",
    "storage": "storage",
    "ssd": "storage",
    "ssdcapacity": "storage",
    "hdd": "storage",
    "harddrivecapacity": "storage",
    "storagecapacity": "storage",
    "gpu": "gpu",
    "graphicscard": "gpu",
    "graphics": "gpu",
    "videocard": "gpu",
    "panel": "panel",
    "paneltype": "panel",
    "displaytype": "panel",
    "displaytechnology": "panel",
    "refreshrate": "refresh_rate",
    "maximumrefreshrate": "refresh_rate",
    "resolution": "resolution",
    "maxresolution": "resolution",
    "maximumresolution": "resolution",
    "screenresolution": "resolution",
    "screensize": "screen_size",
    "displaysize": "screen_size",
    "brand": "brand",
    "manufacturer": "brand",
    "make": "brand",
    "condition": "condition",
    "conditions": "condition",
    "color": "color",
    "colour": "color",
    "finish": "finish",
    "woodfinish": "finish",
    "woodtone": "wood_tone",
    "material": "material",
    "framematerial": "material",
    "seatheight": "seat_height",
    "seattofloorheight": "seat_height",
    "itemheight": "item_height",
    "overallheight": "item_height",
    "height": "item_height",
    "itemwidth": "item_width",
    "overallwidth": "item_width",
    "width": "item_width",
    "itemdepth": "item_depth",
    "seatdepth": "seat_depth",
    "itemlength": "item_length",
    "backheight": "back_height",
    "backrestheight": "back_height",
    "size": "size",
    "shoesize": "size",
    "shoesizes": "size",
    "usshoesize": "size",
    "eushoesize": "size",
    "eurshoesize": "size",
    "euroshoesize": "size",
    "ukshoesize": "size",
    "aushoesize": "size",
    "ramcapacity": "ram",
    "systemmemory": "ram",
    "graphicscardtype": "gpu",
    "graphicsprocessor": "gpu",
    "placementonvehicle": "position",
    "fitment": "fitment",
    "compatibility": "fitment",
    "vehicle": "fitment",
    "lockstatus": "lock_status",
    "lock_status": "lock_status",
    "connectivity": "connectivity",
    "wireless": "connectivity",
    "keyword": "keyword",
    "title": "keyword",
    "waist": "waist",
    "wattage": "wattage",
    "power": "wattage",
    "capacity": "capacity",
    "dimensions": "dimensions",
    "dimension": "dimensions",
    "freeshipping": "free_shipping",
    "returnsaccepted": "returns_accepted",
}

_KNOWN_AST_BRANDS = (
    "hp", "dell", "lenovo", "apple", "samsung", "asus", "acer", "sony", "logitech",
    "canon", "nikon", "fujifilm", "panasonic", "olympus", "nike", "adidas", "puma",
    "new balance", "asics", "nvidia", "amd", "intel", "msi", "gigabyte", "evga",
    "bose", "jbl", "sennheiser", "beats", "dji", "epson", "brother", "lg",
    "microsoft", "google", "kitchenaid", "breville", "ninja", "whirlpool",
    "bosch", "herman miller", "steelcase", "ikea", "ashley", "razer", "corsair",
)

_KNOWN_MATERIALS = (
    "solid oak", "solid wood", "stainless steel", "faux leather", "genuine leather",
    "wooden", "wood", "oak", "walnut", "teak", "pine", "mahogany", "bamboo",
    "leather", "metal", "aluminum", "aluminium", "steel", "glass", "plastic",
    "mesh", "fabric", "velvet", "linen", "ceramic", "silicone", "carbon fiber",
    "denim", "canvas", "cotton", "wool", "polyester", "suede",
)

_KNOWN_COLORS = (
    "black", "white", "silver", "gray", "grey", "red", "blue", "navy",
    "green", "brown", "tan", "beige", "gold", "pink", "purple", "orange",
)

# Standard eBay Browse API top-level inclusion pushdown attributes
_BROWSE_FIELD_ATTRS = {"price", "condition", "free_shipping", "returns_accepted", "location", "buying_option"}


def canonical_attribute_name(raw_name: str) -> str:
    """Normalize an attribute name into canonical snake_case across categories."""
    cleaned = str(raw_name or "").strip()
    if not cleaned:
        return ""
    compact = re.sub(r"[\s_\-]+", "", cleaned).casefold()
    if compact in _ATTR_CANONICAL_MAP:
        return _ATTR_CANONICAL_MAP[compact]
    # Convert CamelCase -> snake_case (e.g. RefreshRate -> refresh_rate)
    s1 = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", cleaned)
    return re.sub(r"[\s\-]+", "_", s1).strip("_").lower()


def ast_to_dict(ast: FilterAST) -> dict[str, Any]:
    """Serialize a complete FilterAST (including metadata) to a JSON-friendly dict."""
    return ast.model_dump(mode="json")


def ast_from_dict(data: dict[str, Any]) -> FilterAST:
    """Deserialize a FilterAST from a persisted dict."""
    if "root" in data:
        return FilterAST(
            root=from_dict(data["root"]),
            schema_version=int(data.get("schema_version") or 1),
            expression_id=str(data.get("expression_id") or uuid4().hex),
            description=data.get("description"),
        )
    return FilterAST(root=from_dict(data))


def _detect_currency_from_text(text: str) -> Optional[str]:
    """Extract explicit currency code if present in the text snippet."""
    if not text:
        return None
    t_low = text.lower()
    if "£" in text or "gbp" in t_low or "pound" in t_low:
        return "GBP"
    if "€" in text or "eur" in t_low or "euro" in t_low:
        return "EUR"
    if "a$" in t_low or re.search(r"\baud\b", t_low):
        return "AUD"
    if "c$" in t_low or re.search(r"\bcad\b", t_low):
        return "CAD"
    if "¥" in text or "jpy" in t_low or "yen" in t_low:
        return "JPY"
    if "₹" in text or "inr" in t_low or "rupee" in t_low or "rupees" in t_low:
        return "INR"
    if "pkr" in t_low or re.search(r"\brs\.?\b", t_low):
        return "PKR"
    if "₩" in text or "krw" in t_low or "won" in t_low:
        return "KRW"
    if "₽" in text or "rub" in t_low or "ruble" in t_low or "rubles" in t_low:
        return "RUB"
    if "₪" in text or "ils" in t_low or "shekel" in t_low or "shekels" in t_low:
        return "ILS"
    if "₫" in text or "vnd" in t_low or "dong" in t_low:
        return "VND"
    if "chf" in t_low or "franc" in t_low or "francs" in t_low:
        return "CHF"
    if "r$" in t_low or "brl" in t_low or "real" in t_low or "reais" in t_low:
        return "BRL"
    if "mxn" in t_low or "peso" in t_low or "pesos" in t_low:
        return "MXN"
    if "pln" in t_low or "zloty" in t_low or "zł" in text:
        return "PLN"
    if "sek" in t_low or "krona" in t_low:
        return "SEK"
    if "$" in text or any(k in t_low for k in ["usd", "dollar", "buck"]):
        return "USD"
    return None


def _parse_typed_value(raw_val: str, attr_name: str) -> tuple[Any, Optional[str]]:
    """Parse value string into (typed_scalar, optional_unit)."""
    s = str(raw_val or "").strip().strip("'\"")
    s_no_comma = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)

    # Explicit Currency: $1500, $2499.99, 1500 USD, 1500 dollars, £50, 50 GBP, €80, 80 EUR, ¥5000, 5000 JPY
    m_curr = re.fullmatch(
        r"(?:([\$£€¥₹₩₽₪₫])\s*(-?\d+(?:\.\d{1,2})?)|(-?\d+(?:\.\d{1,2})?)\s*([\$£€¥₹₩₽₪₫]|usd|dollars?|bucks?|gbp|pounds?|eur|euros?|aud|cad|jpy|yen|inr|rupees?|pkr|krw|won|rub|rubles?|ils|shekels?|vnd|dong|chf|francs?|brl|mxn|pesos?|pln|sek))",
        s_no_comma,
        re.IGNORECASE,
    )
    if m_curr:
        val_str = m_curr.group(2) or m_curr.group(3)
        num = float(val_str)
        curr = _detect_currency_from_text(s_no_comma) or "USD"
        return num, curr

    # Numeric with unit: 32GB, 144Hz, 1.5 cu ft, 8mm, 15.6 inch, 1000W
    m_unit = re.fullmatch(
        r"(-?\d+(?:\.\d+)?)\s*(gb|tb|mb|gib|tib|mib|hz|khz|ghz|w|watt|watts|mm|cm|m|in|inch|inches|cu\s*ft|lbs?|oz|kg|g)\b",
        s_no_comma,
        re.IGNORECASE,
    )
    if m_unit:
        num_str = m_unit.group(1)
        num_val: Any = float(num_str) if "." in num_str else int(num_str)
        raw_u = m_unit.group(2).lower().strip()
        unit_norm = {
            "gb": "GB", "tb": "TB", "mb": "MB", "gib": "GiB", "tib": "TiB", "mib": "MiB",
            "hz": "Hz", "khz": "kHz", "ghz": "GHz",
            "w": "W", "watt": "W", "watts": "W",
            "in": "inch", "inch": "inch", "inches": "inch",
        }.get(raw_u, raw_u)
        return num_val, unit_norm

    # Plain number (never assume unrequested currency)
    if re.fullmatch(r"-?\d+(?:\.\d+)?", s_no_comma):
        num_val = float(s_no_comma) if "." in s_no_comma else int(s_no_comma)
        return num_val, None

    return s, None


def _parse_atom_expressions(atom: str, *, negated_context: bool = False, source_turn: Optional[str] = None) -> list[FilterExpr]:
    """Parse an atomic filter clause (no top-level AND/OR) into one or more FilterExpr nodes."""
    text = str(atom or "").strip()
    if not text:
        return []

    # Restore internal protected range AND
    text = text.replace("__RANGE_AND__", " and ")
    # Normalize commas in numbers
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)

    # Strip benign shopping prefixes / fillers from atomic chunk
    cleaned = re.sub(
        r"^(?:(?:show|find|get|search\s+for|looking\s+for|i\s+(?:want|need|would\s+like)|prefer(?:ably)?)(?:\s+me)?(?:\s+only)?)\s+",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.sub(r"^(?:only|just|with)\s+", "", cleaned, flags=re.IGNORECASE).strip()

    if not cleaned:
        return []

    # 1. Explicit exclusion wrapper verbs inside atom ("exclude damaged", "anything except Chromebook", "avoid leather shoes", "no carrier-locked phones")
    m_excl = re.match(
        r"^(?:anything\s+)?(?:except|other\s+than|exclude|excluding|without|avoid|no)\s+(.+)$",
        cleaned,
        flags=re.IGNORECASE,
    )
    if m_excl and not negated_context:
        inner_target = m_excl.group(1).strip()
        # Recursively parse target under negation context
        inner_nodes = _parse_atom_expressions(inner_target, negated_context=True, source_turn=source_turn)
        if inner_nodes:
            if len(inner_nodes) == 1:
                return [not_(inner_nodes[0])]
            return [not_(or_(*inner_nodes))]
        return [not_(condition("keyword", ComparisonOperator.CONTAINS, inner_target, source_text=text, source_turn=source_turn))]

    # Strip trailing filler nouns inside exclusion/preference atoms like "damaged products", "leather shoes", "carrier-locked phones", "refurbished ones"
    atom_stripped = re.sub(
        r"\s+\b(?:products?|items?|ones?|options?|listings?|devices?)\b$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()

    # 2. Explicit structured key OP value syntax ("Price <= 1500", "Panel = IPS", "Fitment = 2021 Honda Civic", "Heel Drop <= 8mm")
    m_kv = re.match(
        r"^([A-Za-z][A-Za-z0-9 _\-]+?)\s*(<=|>=|!=|<>|=|<|>|:)\s*(.+)$",
        atom_stripped,
    )
    if m_kv:
        raw_attr = m_kv.group(1).strip()
        raw_op = m_kv.group(2)
        raw_val = m_kv.group(3).strip()
        attr = canonical_attribute_name(raw_attr)
        op_map = {
            "=": ComparisonOperator.EQ,
            ":": ComparisonOperator.EQ,
            "!=": ComparisonOperator.NEQ,
            "<>": ComparisonOperator.NEQ,
            "<": ComparisonOperator.LT,
            "<=": ComparisonOperator.LTE,
            ">": ComparisonOperator.GT,
            ">=": ComparisonOperator.GTE,
        }
        op = op_map[raw_op]
        val, unit = _parse_typed_value(raw_val, attr)
        if attr == "condition":
            val = _normalize_condition_label(str(val))
        return [condition(attr, op, val, unit, source_text=text, source_turn=source_turn)]

    # 2b. Natural-language comparison on explicit attribute ("year under 2024", "price under 2000", "mileage under 50000", "rating above 4.5")
    m_attr_comp = re.match(
        r"^([A-Za-z][A-Za-z0-9 _\-]+?)\s+(under|below|less\s+than|at\s+most|up\s+to|no\s+more\s+than|max(?:imum)?|over|above|at\s+least|more\s+than|greater\s+than|min(?:imum)?|no\s+less\s+than)\s+(.+)$",
        atom_stripped,
        re.IGNORECASE,
    )
    if m_attr_comp:
        raw_attr = m_attr_comp.group(1).strip()
        comp_word = re.sub(r"\s+", " ", m_attr_comp.group(2).lower().strip())
        raw_val = m_attr_comp.group(3).strip()
        attr = canonical_attribute_name(raw_attr)
        if comp_word in {"under", "below", "less than"}:
            op = ComparisonOperator.LT
        elif comp_word in {"at most", "up to", "no more than", "max", "maximum"}:
            op = ComparisonOperator.LTE
        elif comp_word in {"over", "above", "more than", "greater than"}:
            op = ComparisonOperator.GT
        elif comp_word in {"at least", "min", "minimum", "no less than"}:
            op = ComparisonOperator.GTE
        else:
            return []
        val, unit = _parse_typed_value(raw_val, attr)
        if attr == "condition":
            val = _normalize_condition_label(str(val))
        return [condition(attr, op, val, unit, source_text=text, source_turn=source_turn)]

    # 3. Explicit attribute range: "year between 2010 and 2020", "price between 500 and 1500"
    m_attr_range = re.match(
        r"^([A-Za-z][A-Za-z0-9 _\-]+?)\s+(?:between|from)\s+(.+?)\s+(?:and|to|-)\s+(.+)$",
        atom_stripped,
        re.IGNORECASE,
    )
    if m_attr_range:
        raw_attr = m_attr_range.group(1).strip()
        attr = canonical_attribute_name(raw_attr)
        v1_raw = m_attr_range.group(2).strip()
        v2_raw = m_attr_range.group(3).strip()
        val1, u1 = _parse_typed_value(v1_raw, attr)
        val2, u2 = _parse_typed_value(v2_raw, attr)
        unit = u1 or u2
        if isinstance(val1, (int, float)) and isinstance(val2, (int, float)):
            # Preserve requested bound order exactly without silent reordering; inverted bounds fail closed
            return [condition(attr, ComparisonOperator.BETWEEN, [val1, val2], unit, source_text=text, source_turn=source_turn)]

    CURR_SYM_PAT = r"[\$£€¥₹₩₽₪₫]"
    CURR_WORD_PAT = r"(?:usd|dollars?|bucks?|gbp|pounds?|eur|euros?|aud|cad|jpy|yen|inr|rupees?|pkr|krw|won|rub|rubles?|ils|shekels?|vnd|dong|chf|francs?|brl|mxn|pesos?|pln|sek)"

    # 4. Standalone Range expression with explicit currency or price keyword: "between $500 and $1500"
    m_range = re.search(
        rf"\b(?:(price|budget)\s+)?(?:between|from)\s*({CURR_SYM_PAT})?\s*(\d+(?:\.\d{{1,2}})?)\s*{CURR_WORD_PAT}?\s*(?:and|to|-)\s*({CURR_SYM_PAT})?\s*(\d+(?:\.\d{{1,2}})?)\s*{CURR_WORD_PAT}?\b",
        atom_stripped,
        re.IGNORECASE,
    )
    if m_range:
        has_curr = bool(m_range.group(2) or m_range.group(4) or re.search(rf"\b{CURR_WORD_PAT}\b", m_range.group(0), re.IGNORECASE))
        has_price_kw = bool(m_range.group(1))
        # Never classify bare numbers as price or year solely by numeric shape
        if has_curr or has_price_kw:
            v1, v2 = float(m_range.group(3)), float(m_range.group(5))
            unit = _detect_currency_from_text(m_range.group(0)) or "USD"
            return [condition("price", ComparisonOperator.BETWEEN, [v1, v2], unit, source_text=text, source_turn=source_turn)]

    extracted: list[FilterExpr] = []
    remaining = atom_stripped

    # 5. Natural-language budget ceiling/floor with explicit currency or price keyword
    m_p_upper = re.search(
        rf"\b(?:(price|budget)\s+)?(under|below|less\s+than|at\s+most|up\s+to|no\s+more\s+than|max(?:imum)?)\s*({CURR_SYM_PAT})?\s*(\d+(?:\.\d{{1,2}})?)\s*{CURR_WORD_PAT}?\b",
        remaining,
        re.IGNORECASE,
    )
    if m_p_upper:
        comp_word = re.sub(r"\s+", " ", m_p_upper.group(2).lower().strip())
        val = float(m_p_upper.group(4))
        has_curr = bool(m_p_upper.group(3) or re.search(rf"\b{CURR_WORD_PAT}\b", m_p_upper.group(0), re.IGNORECASE))
        has_price_kw = bool(m_p_upper.group(1))
        if has_curr or has_price_kw:
            op = ComparisonOperator.LT if comp_word in {"under", "below", "less than"} else ComparisonOperator.LTE
            unit = _detect_currency_from_text(m_p_upper.group(0)) or "USD"
            extracted.append(condition("price", op, val, unit, source_text=text, source_turn=source_turn))
            remaining = (remaining[:m_p_upper.start()] + " " + remaining[m_p_upper.end():]).strip()

    m_p_lower = re.search(
        rf"\b(?:(price|budget)\s+)?(over|above|at\s+least|more\s+than|greater\s+than|min(?:imum)?|no\s+less\s+than)\s*({CURR_SYM_PAT})?\s*(\d+(?:\.\d{{1,2}})?)\s*{CURR_WORD_PAT}?\b",
        remaining,
        re.IGNORECASE,
    )
    if m_p_lower:
        comp_word = re.sub(r"\s+", " ", m_p_lower.group(2).lower().strip())
        val = float(m_p_lower.group(4))
        has_curr = bool(m_p_lower.group(3) or re.search(rf"\b{CURR_WORD_PAT}\b", m_p_lower.group(0), re.IGNORECASE))
        has_price_kw = bool(m_p_lower.group(1))
        if has_curr or has_price_kw:
            op = ComparisonOperator.GT if comp_word in {"over", "above", "more than", "greater than"} else ComparisonOperator.GTE
            unit = _detect_currency_from_text(m_p_lower.group(0)) or "USD"
            extracted.append(condition("price", op, val, unit, source_text=text, source_turn=source_turn))
            remaining = (remaining[:m_p_lower.start()] + " " + remaining[m_p_lower.end():]).strip()

    if not m_p_upper and not m_p_lower:
        m_p_curr = re.search(rf"(?:({CURR_SYM_PAT})\s*(\d+(?:\.\d{{1,2}})?)|(\d+(?:\.\d{{1,2}})?)\s*{CURR_WORD_PAT})\b", remaining, re.IGNORECASE)
        if m_p_curr:
            v_s = m_p_curr.group(2) or m_p_curr.group(3)
            if v_s:
                unit = _detect_currency_from_text(m_p_curr.group(0)) or "USD"
                extracted.append(condition("price", ComparisonOperator.LTE, float(v_s), unit, source_text=text, source_turn=source_turn))
                remaining = (remaining[:m_p_curr.start()] + " " + remaining[m_p_curr.end():]).strip()

    # 5. RAM ("at least 32GB RAM", "16GB RAM")
    m_ram = re.search(
        r"\b(?:(at\s+least|min(?:imum)?|over|more\s+than)\s+)?(\d+)\s*(?:gb|g)\s*(?:ram|memory)\b",
        remaining,
        re.IGNORECASE,
    )
    if m_ram:
        op = ComparisonOperator.GTE if m_ram.group(1) else ComparisonOperator.EQ
        extracted.append(condition("ram", op, int(m_ram.group(2)), "GB", source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_ram.start()] + " " + remaining[m_ram.end():]).strip()

    # 6. Storage / SSD ("512GB SSD", "1TB SSD")
    m_sto = re.search(
        r"\b(?:(at\s+least|min(?:imum)?|over)\s+)?(\d+)\s*(gb|tb)\s*(?:ssd|nvme|hdd|storage|hard\s*drive|drive)\b",
        remaining,
        re.IGNORECASE,
    )
    if m_sto:
        op = ComparisonOperator.GTE if m_sto.group(1) else ComparisonOperator.EQ
        extracted.append(condition("storage", op, int(m_sto.group(2)), m_sto.group(3).upper(), source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_sto.start()] + " " + remaining[m_sto.end():]).strip()

    # 7. GPU ("RTX 4060", "RTX 4070", "8GB GPU") & CPU/Processor ("Intel i7", "AMD Ryzen 7", "Apple M3")
    m_gpu = re.search(r"\b(?:rtx|gtx|rx|radeon)\s*\d{3,4}(?:\s*(?:ti|super|xt))?\b", remaining, re.IGNORECASE)
    if m_gpu:
        gpu_val = re.sub(r"\s+", " ", m_gpu.group(0).upper()).strip()
        extracted.append(condition("gpu", ComparisonOperator.EQ, gpu_val, source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_gpu.start()] + " " + remaining[m_gpu.end():]).strip()

    m_cpu = re.search(r"\b(?:intel\s+(?:core\s+)?i[3579]|amd\s+ryzen\s+\d|apple\s+m[1-4](?:\s+(?:pro|max|ultra))?)\b", remaining, re.IGNORECASE)
    if m_cpu:
        cpu_val = re.sub(r"\s+", " ", m_cpu.group(0)).strip()
        extracted.append(condition("processor", ComparisonOperator.EQ, cpu_val, source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_cpu.start()] + " " + remaining[m_cpu.end():]).strip()

    # 8. Refresh Rate ("144Hz", "at least 144Hz refresh rate")
    m_hz = re.search(r"\b(?:(at\s+least|min(?:imum)?)\s+)?(\d{2,3})\s*hz(?:\s*refresh(?:\s*rate)?)?\b", remaining, re.IGNORECASE)
    if m_hz:
        op = ComparisonOperator.GTE if m_hz.group(1) else ComparisonOperator.EQ
        extracted.append(condition("refresh_rate", op, int(m_hz.group(2)), "Hz", source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_hz.start()] + " " + remaining[m_hz.end():]).strip()

    # 9. Panel Type & Resolution
    m_panel = re.search(r"\b(ips|oled|qled|amoled|va|tn|mini-led|lcd)\b", remaining, re.IGNORECASE)
    if m_panel:
        extracted.append(condition("panel", ComparisonOperator.EQ, m_panel.group(1).upper(), source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_panel.start()] + " " + remaining[m_panel.end():]).strip()

    m_res = re.search(r"\b(4k|8k|1080p|1440p|2160p|qhd|uhd|fhd)\b", remaining, re.IGNORECASE)
    if m_res:
        extracted.append(condition("resolution", ComparisonOperator.EQ, m_res.group(1).upper(), source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_res.start()] + " " + remaining[m_res.end():]).strip()

    # 10. Screen size & Apparel/Shoe size
    m_scr = re.search(r"\b(?:(at\s+least|over|above|min(?:imum)?)\s+)?(\d{1,2}(?:\.\d+)?)\s*(?:inch|inches|\")\b", remaining, re.IGNORECASE)
    if m_scr:
        op = ComparisonOperator.GTE if m_scr.group(1) else ComparisonOperator.EQ
        val_s = m_scr.group(2)
        val_num = float(val_s) if "." in val_s else int(val_s)
        extracted.append(condition("screen_size", op, val_num, "inch", source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_scr.start()] + " " + remaining[m_scr.end():]).strip()

    m_size = re.search(r"\bsize\s+([a-z0-9]+(?:\.\d+)?)\b", remaining, re.IGNORECASE)
    if m_size:
        sz = m_size.group(1).upper() if m_size.group(1).isalpha() else m_size.group(1)
        extracted.append(condition("size", ComparisonOperator.EQ, sz, source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_size.start()] + " " + remaining[m_size.end():]).strip()

    # 11. Condition
    m_cond = re.search(
        r"\b(excellent\s+refurbished|certified\s+refurbished|refurbished|renewed|brand\s+new|only\s+new|open[-\s]*box|damaged|used|new)\b",
        remaining,
        re.IGNORECASE,
    )
    if m_cond:
        extracted.append(condition("condition", ComparisonOperator.EQ, _normalize_condition_label(m_cond.group(1)), source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_cond.start()] + " " + remaining[m_cond.end():]).strip()

    # 12. Lock status / Connectivity / Shipping toggles
    m_lock = re.search(r"\b(carrier[-\s]*locked|unlocked)\b", remaining, re.IGNORECASE)
    if m_lock:
        val_lk = "carrier-locked" if "locked" in m_lock.group(1).lower() and "un" not in m_lock.group(1).lower() else "Unlocked"
        extracted.append(condition("lock_status", ComparisonOperator.EQ, val_lk, source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_lock.start()] + " " + remaining[m_lock.end():]).strip()

    m_conn = re.search(r"\b(bluetooth|wireless|wired)\b", remaining, re.IGNORECASE)
    if m_conn:
        extracted.append(condition("connectivity", ComparisonOperator.EQ, m_conn.group(1).capitalize(), source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_conn.start()] + " " + remaining[m_conn.end():]).strip()

    if re.search(r"\bfree\s+shipping\b", remaining, re.IGNORECASE):
        extracted.append(condition("free_shipping", ComparisonOperator.EQ, True, source_text=text, source_turn=source_turn))
        remaining = re.sub(r"\bfree\s+shipping\b", "", remaining, flags=re.IGNORECASE).strip()

    # 13. Material
    for mat in _KNOWN_MATERIALS:
        m_mat = re.search(rf"\b{re.escape(mat)}\b", remaining, re.IGNORECASE)
        if m_mat:
            norm_m = "wood" if mat in {"wooden", "wood", "solid wood", "solid oak", "oak", "walnut", "teak", "pine", "mahogany", "bamboo"} else mat.lower()
            extracted.append(condition("material", ComparisonOperator.EQ, norm_m, source_text=text, source_turn=source_turn))
            remaining = re.sub(rf"\b{re.escape(mat)}\b", " ", remaining, flags=re.IGNORECASE).strip()
            break

    # 14. Color
    for col in _KNOWN_COLORS:
        if re.search(rf"\b{re.escape(col)}\b", remaining, re.IGNORECASE):
            norm_c = "gray" if col == "grey" else col.lower()
            extracted.append(condition("color", ComparisonOperator.EQ, norm_c, source_text=text, source_turn=source_turn))
            remaining = re.sub(rf"\b{re.escape(col)}\b", " ", remaining, flags=re.IGNORECASE).strip()
            break

    # 15. Brand
    for br in _KNOWN_AST_BRANDS:
        if re.search(rf"\b{re.escape(br)}\b", remaining, re.IGNORECASE):
            br_label = br.upper() if len(br) <= 3 or br in {"asus", "acer", "sony", "bose", "jbl", "amd", "msi", "evga", "nvidia", "ikea"} else br.title()
            extracted.append(condition("brand", ComparisonOperator.EQ, br_label, source_text=text, source_turn=source_turn))
            remaining = re.sub(rf"\b{re.escape(br)}\b", " ", remaining, flags=re.IGNORECASE).strip()
            break

    # 16. Standalone quantity+unit in OR branch (e.g. "256GB", "32GB")
    m_bare_cap = re.search(r"\b(\d+)\s*(gb|tb)\b", remaining, re.IGNORECASE)
    if m_bare_cap and not m_ram and not m_sto:
        num = int(m_bare_cap.group(1))
        u = m_bare_cap.group(2).upper()
        # Guess storage for >= 128GB or TB; ambiguity resolved by sibling context if needed
        attr_guess = "storage" if (u == "TB" or num >= 128) else "ram"
        extracted.append(condition(attr_guess, ComparisonOperator.EQ, num, u, source_text=text, source_turn=source_turn))
        remaining = (remaining[:m_bare_cap.start()] + " " + remaining[m_bare_cap.end():]).strip()

    # 17. Inside explicit NOT context, unknown remaining word (like "Chromebook" in "NOT Chromebook")
    # must become a keyword exclusion rather than silently dropped!
    if negated_context and not extracted:
        kw = re.sub(r"\s+", " ", remaining).strip(" .,-?!'\"")
        if kw:
            extracted.append(condition("keyword", ComparisonOperator.CONTAINS, kw, source_text=text, source_turn=source_turn))

    return extracted


def _normalize_condition_label(raw: str) -> str:
    low = str(raw or "").lower().strip()
    if "excellent" in low and "refurb" in low:
        return "Excellent - Refurbished"
    if "certified" in low and "refurb" in low:
        return "Certified - Refurbished"
    if "refurb" in low or "renew" in low:
        return "Refurbished"
    if "open" in low and "box" in low:
        return "Open Box"
    if "damag" in low or "part" in low:
        return "Damaged"
    if "used" in low:
        return "Used"
    if "new" in low:
        return "New"
    return raw.strip().title()


def _tokenize_boolean_query(text: str) -> list[tuple[str, str]]:
    """Tokenize boolean expression into [('LPAREN'|'RPAREN'|'AND'|'OR'|'NOT'|'ATOM', val)]."""
    # Normalize formatted numbers & protect 'between X and Y' / 'from X to Y' ranges
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", str(text or ""))
    s = re.sub(
        r"\b((?:between|from)\s*\$?\s*\d+(?:\.\d+)?(?:\s*(?:usd|dollars?))?)\s+and\s+(\$?\s*\d+(?:\.\d+)?)\b",
        r"\1__RANGE_AND__\2",
        s,
        flags=re.IGNORECASE,
    )
    # Normalize "AND NOT", comma-separated conjunctions, and natural "with" conjunction (outside "compatible with")
    s = re.sub(r",\s*(?=\band\b|\bor\b)", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*,\s+", " AND ", s)
    s = re.sub(r"(?<!compatible)\s+\bwith\b\s+(?=\(|\S)", " AND ", s, flags=re.IGNORECASE)

    pattern = re.compile(
        r"(\(|\)|&&|\|\||\bAND\b|\bOR\b|\bNOT\b)",
        re.IGNORECASE,
    )
    raw_parts = pattern.split(s)
    tokens: list[tuple[str, str]] = []
    for part in raw_parts:
        p = part.strip()
        if not p:
            continue
        up = p.upper()
        if p == "(":
            tokens.append(("LPAREN", "("))
        elif p == ")":
            tokens.append(("RPAREN", ")"))
        elif up in {"AND", "&&"}:
            tokens.append(("AND", "AND"))
        elif up in {"OR", "||"}:
            tokens.append(("OR", "OR"))
        elif up == "NOT":
            tokens.append(("NOT", "NOT"))
        else:
            tokens.append(("ATOM", p))
    return tokens


def _same_attribute(a: FilterExpr, b: FilterExpr) -> Optional[str]:
    """If both nodes are simple condition nodes on the exact same attribute, return its name."""
    if isinstance(a, FilterConditionNode) and isinstance(b, FilterConditionNode):
        if a.condition.attribute == b.condition.attribute:
            return a.condition.attribute
    return None


def _propagate_or_attribute(branches: list[FilterExpr]) -> list[FilterExpr]:
    """Propagate shared attribute context inside unlabelled OR branches (e.g. '16GB or 32GB RAM' -> both RAM)."""
    if len(branches) < 2:
        return branches
    last = branches[-1]
    if not isinstance(last, FilterConditionNode) or not last.condition.unit:
        return branches
    target_attr = last.condition.attribute
    target_unit = last.condition.unit
    target_st = str(last.condition.source_text or "").lower()
    if not re.search(r"\b" + re.escape(target_attr) + r"\b", target_st):
        return branches

    updated: list[FilterExpr] = []
    for b in branches[:-1]:
        if isinstance(b, FilterConditionNode) and b.condition.attribute != target_attr and b.condition.unit == target_unit:
            b_st = str(b.condition.source_text or "").lower()
            if not re.search(r"\b" + re.escape(b.condition.attribute) + r"\b", b_st):
                c = b.condition
                updated.append(condition(
                    target_attr, c.operator, c.value, c.unit,
                    strength=c.strength, origin=c.origin,
                    source_text=c.source_text, source_turn=c.source_turn,
                ))
                continue
        updated.append(b)
    updated.append(last)
    return updated


def _simplify_group(operator: LogicalOperator, nodes: list[FilterExpr]) -> Optional[FilterExpr]:
    """Cleanly flatten identical associative operators and drop empty branches."""
    flat: list[FilterExpr] = []
    for n in nodes:
        if n is None:
            continue
        if isinstance(n, FilterGroupNode) and n.group.operator == operator:
            flat.extend(n.group.children)
        else:
            flat.append(n)
    if not flat:
        return None
    if len(flat) == 1:
        return flat[0]
    if operator == LogicalOperator.OR:
        flat = _propagate_or_attribute(flat)
    return group(operator, *flat)


def parse_filter_ast(
    text: str,
    *,
    source_turn: Optional[str] = None,
    description: Optional[str] = None,
) -> Optional[FilterAST]:
    """Parse natural-language or boolean filter query into a validated FilterAST.

    Operator precedence: Parentheses ``()`` > ``NOT`` > ``AND`` > ``OR``.
    Wait: for unparenthesized natural English strings combining ``A and X or Y and B`` where
    ``X`` and ``Y`` share the same attribute (e.g. ``RTX 4060 or RTX 4070``), ``X or Y``
    is normalized into an inner OR group so user intent is never inverted by flat scanning.
    """
    if not text or not str(text).strip():
        return None

    tokens = _tokenize_boolean_query(text)
    if not tokens:
        return None

    # Pre-bind unparenthesized same-attribute "X OR Y" pairs inside flat token streams
    # when enclosed by top-level ANDs (e.g. "Laptop under 1500 and RTX 4060 or RTX 4070 and 32GB RAM")
    has_parens = any(tok[0] == "LPAREN" for tok in tokens)
    if not has_parens and any(tok[0] == "AND" for tok in tokens) and any(tok[0] == "OR" for tok in tokens):
        bound_tokens: list[tuple[str, str]] = []
        i = 0
        while i < len(tokens):
            if (
                i + 2 < len(tokens)
                and tokens[i][0] == "ATOM"
                and tokens[i + 1][0] == "OR"
                and tokens[i + 2][0] == "ATOM"
            ):
                # Consume full chained OR run: ATOM (OR ATOM)+
                j = i
                bound_tokens.append(("LPAREN", "("))
                bound_tokens.append(tokens[j])
                while j + 2 < len(tokens) and tokens[j + 1][0] == "OR" and tokens[j + 2][0] == "ATOM":
                    bound_tokens.append(tokens[j + 1])
                    bound_tokens.append(tokens[j + 2])
                    j += 2
                bound_tokens.append(("RPAREN", ")"))
                i = j + 1
            else:
                bound_tokens.append(tokens[i])
                i += 1
        tokens = bound_tokens

    pos = [0]

    def peek() -> Optional[tuple[str, str]]:
        return tokens[pos[0]] if pos[0] < len(tokens) else None

    def consume() -> tuple[str, str]:
        tok = tokens[pos[0]]
        pos[0] += 1
        return tok

    def parse_or() -> Optional[FilterExpr]:
        left = parse_and()
        items: list[FilterExpr] = [left] if left is not None else []
        while peek() and peek()[0] == "OR":  # type: ignore[index]
            consume()
            right = parse_and()
            if right is not None:
                items.append(right)
        return _simplify_group(LogicalOperator.OR, items)

    def parse_and() -> Optional[FilterExpr]:
        left = parse_not()
        items: list[FilterExpr] = [left] if left is not None else []
        while peek() and peek()[0] == "AND":  # type: ignore[index]
            consume()
            right = parse_not()
            if right is not None:
                items.append(right)
        return _simplify_group(LogicalOperator.AND, items)

    def parse_not(negated: bool = False) -> Optional[FilterExpr]:
        if peek() and peek()[0] == "NOT":  # type: ignore[index]
            consume()
            child = parse_not(negated=not negated)
            if child is None:
                return None
            return not_(child)
        return parse_primary(negated=negated)

    def parse_primary(negated: bool = False) -> Optional[FilterExpr]:
        tok = peek()
        if not tok:
            return None
        if tok[0] == "LPAREN":
            consume()
            inner = parse_or()
            if peek() and peek()[0] == "RPAREN":  # type: ignore[index]
                consume()
            return inner
        if tok[0] == "ATOM":
            consume()
            exprs = _parse_atom_expressions(tok[1], negated_context=negated, source_turn=source_turn)
            return _simplify_group(LogicalOperator.AND, exprs)
        return None

    root_expr = parse_or()
    if root_expr is None:
        return None
    return FilterAST(root=root_expr, description=description or text.strip())


def extract_ast_attributes(expr: Optional[FilterExpr]) -> set[str]:
    """Collect all attribute names referenced inside a FilterExpr tree."""
    if expr is None:
        return set()
    if isinstance(expr, FilterConditionNode):
        return {expr.condition.attribute}
    if isinstance(expr, FilterGroupNode):
        out: set[str] = set()
        for c in expr.group.children:
            out.update(extract_ast_attributes(c))
        return out
    return set()


def _prune_ast_expr(expr: FilterExpr, attr_set: set[str]) -> Optional[FilterExpr]:
    """Recursively remove any condition referencing attributes in attr_set."""
    if isinstance(expr, FilterConditionNode):
        canon = canonical_attribute_name(expr.condition.attribute)
        if expr.condition.attribute.lower() in attr_set or canon in attr_set:
            return None
        return expr
    if isinstance(expr, FilterGroupNode):
        op = expr.group.operator
        if op == LogicalOperator.NOT:
            kept = _prune_ast_expr(expr.group.children[0], attr_set)
            return not_(kept) if kept is not None else None
        if op == LogicalOperator.OR:
            kept_children = []
            for c in expr.group.children:
                k = _prune_ast_expr(c, attr_set)
                if k is None:
                    # An alternative in the OR is now unconstrained; the entire OR is satisfied/unconstrained
                    return None
                kept_children.append(k)
            return _simplify_group(op, kept_children)
        kept_children = [k for c in expr.group.children if (k := _prune_ast_expr(c, attr_set)) is not None]
        return _simplify_group(op, kept_children)
    return expr


def _prune_price_bound_expr(expr: FilterExpr, bound: str) -> Optional[FilterExpr]:
    """Prune only upper ('max') or lower ('min') price conditions, rewriting BETWEEN cleanly."""
    if isinstance(expr, FilterConditionNode):
        cond = expr.condition
        canon = canonical_attribute_name(cond.attribute)
        if canon not in {"price", "budget"}:
            return expr
        op = cond.operator
        if bound == "min":
            if op in {ComparisonOperator.GT, ComparisonOperator.GTE, ComparisonOperator.EQ}:
                return None
            if op == ComparisonOperator.BETWEEN and isinstance(cond.value, (list, tuple)) and len(cond.value) == 2:
                return condition(
                    cond.attribute,
                    ComparisonOperator.LTE,
                    cond.value[1],
                    unit=cond.unit,
                    strength=cond.strength,
                    origin=cond.origin,
                    source_text=cond.source_text,
                    source_turn=cond.source_turn,
                )
            return expr
        if bound == "max":
            if op in {ComparisonOperator.LT, ComparisonOperator.LTE, ComparisonOperator.EQ}:
                return None
            if op == ComparisonOperator.BETWEEN and isinstance(cond.value, (list, tuple)) and len(cond.value) == 2:
                return condition(
                    cond.attribute,
                    ComparisonOperator.GTE,
                    cond.value[0],
                    unit=cond.unit,
                    strength=cond.strength,
                    origin=cond.origin,
                    source_text=cond.source_text,
                    source_turn=cond.source_turn,
                )
            return expr
        return None
    if isinstance(expr, FilterGroupNode):
        op = expr.group.operator
        if op == LogicalOperator.NOT:
            # Under negation, bound inverts: NOT(price > 500) is an upper bound; NOT(price < 100) is a lower bound
            inverted_bound = "max" if bound == "min" else ("min" if bound == "max" else bound)
            kept = _prune_price_bound_expr(expr.group.children[0], inverted_bound)
            return not_(kept) if kept is not None else None
        if op == LogicalOperator.OR:
            kept_children = []
            for c in expr.group.children:
                k = _prune_price_bound_expr(c, bound)
                if k is None:
                    # An alternative in the OR is now unconstrained; the entire OR is satisfied/unconstrained
                    return None
                kept_children.append(k)
            return _simplify_group(op, kept_children)
        kept_children = [k for c in expr.group.children if (k := _prune_price_bound_expr(c, bound)) is not None]
        return _simplify_group(op, kept_children)
    return expr


def remove_attribute_from_ast(ast: Optional[FilterAST], attribute: str) -> Optional[FilterAST]:
    """Remove all conditions matching ``attribute`` while preserving unrelated AST structure."""
    if ast is None:
        return None
    canon = canonical_attribute_name(attribute)
    compact = re.sub(r"[\s_\-]+", "", str(attribute or "").casefold())
    if compact in {"pricemin", "budgetmin", "minprice"}:
        pruned = _prune_price_bound_expr(ast.root, "min")
        return FilterAST(root=pruned, description=ast.description) if pruned is not None else None
    if compact in {"pricemax", "budgetmax", "maxprice"}:
        pruned = _prune_price_bound_expr(ast.root, "max")
        return FilterAST(root=pruned, description=ast.description) if pruned is not None else None
    targets = {attribute.lower(), canon}
    if canon == "price":
        targets.update({"price", "budget", "price_min", "price_max"})
    elif canon == "condition":
        targets.update({"condition", "conditions"})
    pruned = _prune_ast_expr(ast.root, targets)
    if pruned is None:
        return None
    return FilterAST(root=pruned, description=ast.description)


def _node_top_level_replace_attrs(expr: FilterExpr) -> set[str]:
    """Return attributes introduced as direct requirements/disjunctions in a new turn.

    Positive conditions replace prior positive constraints on the same attribute
    (e.g. changing price from $1500 to $1200, or changing brand from HP to Dell).
    Pure NOT exclusions are additive and do not erase existing positive constraints.
    """
    if isinstance(expr, FilterConditionNode):
        return {expr.condition.attribute}
    if isinstance(expr, FilterGroupNode):
        if expr.group.operator == LogicalOperator.NOT:
            return set()
        if expr.group.operator == LogicalOperator.OR:
            attrs = extract_ast_attributes(expr)
            # Disjunction over one attribute replaces prior values for that attribute
            return attrs if len(attrs) == 1 else set()
        attrs: set[str] = set()
        for child in expr.group.children:
            attrs.update(_node_top_level_replace_attrs(child))
        return attrs
    return set()


def merge_filter_asts(
    base: Optional[FilterAST],
    incoming: Optional[FilterAST],
    *,
    replace_attributes: Optional[set[str]] = None,
) -> Optional[FilterAST]:
    """Merge a follow-up turn's FilterAST into an existing task FilterAST without flattening.

    Updates constraints on attributes mentioned in ``incoming`` while preserving all
    unrelated nested OR/NOT/range branches from prior turns. Exclusions (NOT groups)
    accumulate cumulatively.
    """
    if base is None:
        return incoming
    if incoming is None:
        return base

    to_replace = set(replace_attributes or set()) | _node_top_level_replace_attrs(incoming.root)
    base_kept = _prune_ast_expr(base.root, {canonical_attribute_name(a) for a in to_replace} | to_replace) if to_replace else base.root

    if base_kept is None:
        return incoming

    combined = _simplify_group(LogicalOperator.AND, [base_kept, incoming.root])
    if combined is None:
        return base
    return FilterAST(root=combined, description=base.description or incoming.description)


def compile_browse_pushdown(ast: Optional[FilterAST]) -> dict[str, Any]:
    """Extract only Boolean-semantics-preserving predicates for eBay Browse API pushdown.

    Soundness invariants:
    - Top-level AND price bounds, conditions (EQ/IN), and same-attribute equality/OR groups
      can be pushed safely because eBay Browse API intersects top-level filters AND joins
      pipe-separated values within a single aspect with OR.
    - Mixed-attribute OR groups (e.g. RefreshRate >= 144Hz OR Resolution = 4K), numeric
      inequalities on aspects (RAM >= 32GB, RefreshRate >= 144Hz), and NOT exclusions
      (NOT Refurbished, NOT Damaged) are HELD BACK for local FilterASTEvaluator evaluation
      so eBay never accidentally excludes valid candidates.
    """
    plan: dict[str, Any] = {
        "api_price_min": None,
        "api_price_max": None,
        "api_conditions": [],
        "api_aspects": {},
        "api_toggles": {},
        "pushed_attributes": [],
        "local_only_reasons": [],
        "local_only_attributes": {},
        "residual_ast": ast,
    }
    if ast is None:
        return plan

    def collect_conjuncts(expr: FilterExpr) -> list[FilterExpr]:
        if isinstance(expr, FilterGroupNode) and expr.group.operator == LogicalOperator.AND:
            out: list[FilterExpr] = []
            for c in expr.group.children:
                out.extend(collect_conjuncts(c))
            return out
        return [expr]

    for node in collect_conjuncts(ast.root):
        if isinstance(node, FilterConditionNode):
            c = node.condition
            attr = canonical_attribute_name(c.attribute)
            if attr == "price":
                if c.operator in {ComparisonOperator.LTE, ComparisonOperator.LT}:
                    plan["api_price_max"] = float(c.value)
                    plan["pushed_attributes"].append("price_max")
                elif c.operator in {ComparisonOperator.GTE, ComparisonOperator.GT}:
                    plan["api_price_min"] = float(c.value)
                    plan["pushed_attributes"].append("price_min")
                elif c.operator == ComparisonOperator.BETWEEN and isinstance(c.value, (list, tuple)) and len(c.value) == 2:
                    plan["api_price_min"] = float(c.value[0])
                    plan["api_price_max"] = float(c.value[1])
                    plan["pushed_attributes"].extend(["price_min", "price_max"])
                elif c.operator == ComparisonOperator.EQ:
                    plan["api_price_min"] = float(c.value)
                    plan["api_price_max"] = float(c.value)
                    plan["pushed_attributes"].append("price")
                continue

            if attr == "condition":
                if c.operator == ComparisonOperator.EQ:
                    plan["api_conditions"].append(str(c.value))
                    plan["pushed_attributes"].append("condition")
                elif c.operator == ComparisonOperator.IN and isinstance(c.value, (list, tuple)):
                    plan["api_conditions"].extend(str(v) for v in c.value)
                    plan["pushed_attributes"].append("condition")
                else:
                    msg = f"condition:{c.operator.value} kept local"
                    plan["local_only_reasons"].append(msg)
                    plan["local_only_attributes"]["condition"] = msg
                continue

            if attr in {"free_shipping", "returns_accepted"} and c.operator == ComparisonOperator.EQ and c.value is True:
                plan["api_toggles"][attr] = True
                plan["pushed_attributes"].append(attr)
                continue

            if attr == "keyword":
                msg = f"keyword:{c.operator.value} evaluated locally"
                plan["local_only_reasons"].append(msg)
                plan["local_only_attributes"]["keyword"] = msg
                continue

            # Aspects: ONLY push exact positive membership (EQ/IN); numeric inequalities (>=, <=, >) remain local
            if c.operator == ComparisonOperator.EQ:
                val_s = f"{c.value} {c.unit}".strip() if c.unit else str(c.value)
                if attr in plan["api_aspects"]:
                    existing = plan["api_aspects"][attr]
                    if val_s not in existing:
                        # Multiple different EQ conditions on same aspect under AND cannot be pushed as OR to Browse API
                        del plan["api_aspects"][attr]
                        if attr in plan["pushed_attributes"]:
                            plan["pushed_attributes"].remove(attr)
                        msg = f"{attr} has multiple contradictory EQ conjuncts under AND; kept local"
                        plan["local_only_reasons"].append(msg)
                        plan["local_only_attributes"][attr] = msg
                elif attr not in plan["local_only_attributes"]:
                    plan["api_aspects"][attr] = [val_s]
                    plan["pushed_attributes"].append(attr)
            elif c.operator == ComparisonOperator.IN and isinstance(c.value, (list, tuple)):
                vals = [f"{v} {c.unit}".strip() if c.unit else str(v) for v in c.value]
                if attr in plan["api_aspects"]:
                    del plan["api_aspects"][attr]
                    if attr in plan["pushed_attributes"]:
                        plan["pushed_attributes"].remove(attr)
                    msg = f"{attr} has multiple conjuncts under AND; kept local"
                    plan["local_only_reasons"].append(msg)
                    plan["local_only_attributes"][attr] = msg
                elif attr not in plan["local_only_attributes"]:
                    plan["api_aspects"][attr] = vals
                    plan["pushed_attributes"].append(attr)
            else:
                msg = f"{attr}:{c.operator.value} kept local (Browse API lacks numeric inequality over aspects)"
                plan["local_only_reasons"].append(msg)
                plan["local_only_attributes"][attr] = msg

        elif isinstance(node, FilterGroupNode):
            op = node.group.operator
            if op == LogicalOperator.NOT:
                attrs = sorted(extract_ast_attributes(node))
                msg = f"NOT({', '.join(attrs)}) kept local (negation not sound in Browse API)"
                plan["local_only_reasons"].append(msg)
                for a in attrs:
                    plan["local_only_attributes"][canonical_attribute_name(a)] = msg
                continue

            if op == LogicalOperator.OR:
                # Safe to push ONLY when ALL branches are pure EQ/IN conditions on the exact SAME attribute
                children = node.group.children
                same_attr = None
                all_eq_same = True
                vals: list[str] = []
                for ch in children:
                    if not isinstance(ch, FilterConditionNode):
                        all_eq_same = False
                        break
                    c_ch = ch.condition
                    ch_attr = canonical_attribute_name(c_ch.attribute)
                    if same_attr is None:
                        same_attr = ch_attr
                    elif ch_attr != same_attr:
                        all_eq_same = False
                        break
                    if c_ch.operator not in {ComparisonOperator.EQ, ComparisonOperator.IN} or ch_attr in {"price", "keyword"}:
                        all_eq_same = False
                        break
                    if c_ch.operator == ComparisonOperator.IN and isinstance(c_ch.value, (list, tuple)):
                        vals.extend(f"{v} {c_ch.unit}".strip() if c_ch.unit else str(v) for v in c_ch.value)
                    else:
                        vals.append(f"{c_ch.value} {c_ch.unit}".strip() if c_ch.unit else str(c_ch.value))

                if all_eq_same and same_attr and vals:
                    if same_attr == "condition":
                        plan["api_conditions"].extend(vals)
                    else:
                        plan["api_aspects"].setdefault(same_attr, []).extend(vals)
                    plan["pushed_attributes"].append(f"OR:{same_attr}")
                else:
                    or_attrs = sorted(extract_ast_attributes(node))
                    msg = f"Mixed/complex OR({', '.join(or_attrs)}) kept local to avoid Browse API false-negative exclusion"
                    plan["local_only_reasons"].append(msg)
                    for a in or_attrs:
                        plan["local_only_attributes"][canonical_attribute_name(a)] = msg

    return plan

