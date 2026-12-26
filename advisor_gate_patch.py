"""Presentation-only guard for existing eBay EligibilityGate and item fact checker.

Integration patch: move these helpers into artemis/ai/conversational_advisor.py
(or import temporarily from this module). This is NOT a replacement evaluator.
"""
from __future__ import annotations

from typing import Any, Mapping


def _value(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _item_id(item: Mapping[str, Any]) -> str:
    for field in ("itemId", "item_id", "id"):
        value = item.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise ValueError("Candidate lacks a usable source listing identifier")


def _hard_function_ids(requirements: list[Mapping[str, Any]]) -> tuple[str, ...]:
    result: list[str] = []
    for req in requirements:
        if not isinstance(req, Mapping):
            raise TypeError("Requirements must be serialized mappings")
        if req.get("strength", "hard") != "hard":
            continue
        if not (
            req.get("semantic_role") in ("functional", "environmental", "use_case")
            or req.get("field") in ("functional_requirement", "environmental_context", "use_case", "intended_use")
        ):
            continue
        identity = req.get("requirement_id") or req.get("id")
        if not isinstance(identity, str) or not identity:
            raise ValueError("A mandatory functional requirement needs stable identification")
        result.append(identity)
    return tuple(dict.fromkeys(result))


def verified_for_presentation(
    *,
    candidate_items: list[dict[str, Any]],
    eligibility_result: Any,
    requirements: list[Mapping[str, Any]],
    fact_verdicts: Mapping[str, Mapping[str, Mapping[str, Any]]],
    task_id: str,
    search_fingerprint: str,
    explicit_functional_purpose: bool,
) -> list[dict[str, Any]]:
    """Whitelist only existing evaluator MATCHes with matching item-level facts.

    fact_verdicts must be produced from the existing item fact checker with
    listing-scoped evidence; never derive them from the LLM's prose.
    A missing/invalid verdict is UNKNOWN, *not* MATCH.
    """
    if not task_id or not search_fingerprint:
        raise ValueError("Task identity and search fingerprint are required")
    if eligibility_result is None:
        return []
    hard_function_ids = _hard_function_ids(requirements)
    # Extraction failure must never erase an explicit buyer requirement.
    if explicit_functional_purpose and not hard_function_ids:
        return []
    eligible_items = _value(eligibility_result, "eligible", []) or []
    matches: set[str] = set()
    for evaluated in eligible_items:
        item = _value(evaluated, "item")
        if isinstance(item, Mapping):
            try:
                matches.add(_item_id(item))
            except ValueError:
                continue

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in candidate_items:
        try:
            iid = _item_id(item)
        except ValueError:
            continue
        if iid in seen or iid not in matches:
            continue
        seen.add(iid)
        evidence = fact_verdicts.get(iid) or {}
        all_functions_verified = True
        for req_id in hard_function_ids:
            verdict = evidence.get(req_id) or {}
            if not (
                verdict.get("status") == "MATCH"
                and verdict.get("source_item_id") == iid
                and verdict.get("task_id") == task_id
                and verdict.get("search_fingerprint") == search_fingerprint
                and bool(verdict.get("evidence_source"))
            ):
                all_functions_verified = False
                break
        if not all_functions_verified:
            continue
        # Pass source-backed factual fields to the advisor while preserving item metadata.
        merged_item = dict(item)
        merged_item.update({
            "itemId": iid,
            "title": item.get("title"),
            "price": item.get("price"),
            "condition": item.get("condition"),
            "itemWebUrl": item.get("itemWebUrl"),
        })
        result.append(merged_item)
    return result


def safe_no_verified_speech(*, original_request: str) -> str:
    """Use only when verified_for_presentation() returns no suitable items."""
    return (
        "I searched for options based on your request, but the available "
        "listing evidence does not verify that any candidate meets every "
        "required function. I won't recommend an unverified item. "
        "I can refine the search or examine more listing details."
    )
