"""Recommendation Integrity: Constraint Provenance, Unsupported Filter Disclosure,
and Strict PASS / FAIL / UNKNOWN Listing Verification.

Universal, zero-hardcoding rules:
- PASS: Listing evidence explicitly supports every active hard constraint.
- FAIL: Listing evidence contradicts any active hard constraint.
- UNKNOWN: Listing lacks explicit evidence for >=1 hard constraint (NEVER promoted to PASS).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class ConstraintSource(str, Enum):
    USER_EXPLICIT = "user_explicit"
    LLM_INFERRED = "llm_inferred"
    EBAY_DISCOVERED = "ebay_discovered"
    SYSTEM_DEFAULT = "system_default"


class VerificationVerdict(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"


@dataclass
class ConstraintProvenanceRecord:
    attribute: str
    value: Any
    source: ConstraintSource
    status: str  # confirmed | tentative | unsupported
    is_hard_constraint: bool
    task_id: Optional[str] = None
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "attribute": self.attribute,
            "value": self.value,
            "source": self.source.value,
            "status": self.status,
            "is_hard_constraint": self.is_hard_constraint,
            "task_id": self.task_id,
            "updated_at": self.updated_at,
        }


def _extract_price(item: Dict[str, Any]) -> Optional[float]:
    p = item.get("price")
    if isinstance(p, dict):
        p = p.get("value")
    if p is None:
        return None
    try:
        return float(p)
    except (TypeError, ValueError):
        return None


def _listing_text_and_aspects(item: Dict[str, Any]) -> Tuple[str, Dict[str, str]]:
    """Build normalized searchable text + lowercase localizedAspects map from a listing."""
    parts = [
        str(item.get("title") or ""),
        str(item.get("shortDescription") or ""),
        str(item.get("condition") or ""),
        str(item.get("brand") or ""),
    ]
    aspects_map: Dict[str, str] = {}
    raw_aspects = item.get("localizedAspects") or item.get("aspects") or []
    if isinstance(raw_aspects, list):
        for entry in raw_aspects:
            if isinstance(entry, dict) and entry.get("name"):
                k = str(entry["name"]).strip().lower()
                v = str(entry.get("value") or "").strip().lower()
                if k and v:
                    aspects_map[k] = v
                    parts.append(f"{k} {v}")
    elif isinstance(raw_aspects, dict):
        for k, v in raw_aspects.items():
            ks = str(k).strip().lower()
            vs = " ".join(str(x) for x in v).lower() if isinstance(v, list) else str(v).strip().lower()
            if ks and vs:
                aspects_map[ks] = vs
                parts.append(f"{ks} {vs}")
    return " ".join(parts).lower(), aspects_map


class RecommendationIntegrityEngine:
    """Universal provenance builder and PASS/FAIL/UNKNOWN listing verifier."""

    _HARD_SCALAR_FIELDS = ("price_min", "price_max", "brand", "conditions")

    @classmethod
    def build_provenance_records(
        cls,
        constraints: Optional[Dict[str, Any]],
        *,
        task_id: Optional[str] = None,
        unsupported_filters: Optional[List[Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Assemble normalized provenance records for all active constraints."""
        c = constraints if isinstance(constraints, dict) else {}
        now = time.time()
        unsupported_norm = {
            str(u.get("name") or u.get("field") or u if isinstance(u, dict) else u).strip().lower()
            for u in (unsupported_filters or c.get("unsupported_filters") or [])
            if u
        }
        records: List[Dict[str, Any]] = []

        for key in cls._HARD_SCALAR_FIELDS:
            val = c.get(key)
            if val in (None, "", [], {}):
                continue
            is_unsup = key.lower() in unsupported_norm
            records.append(
                ConstraintProvenanceRecord(
                    attribute=key,
                    value=val,
                    source=ConstraintSource.USER_EXPLICIT,
                    status="unsupported" if is_unsup else "confirmed",
                    is_hard_constraint=True,
                    task_id=task_id or c.get("current_task_id"),
                    updated_at=now,
                ).to_dict()
            )

        aspect_filters = c.get("aspect_filters") or {}
        if isinstance(aspect_filters, dict):
            for ak, av in aspect_filters.items():
                if av in (None, "", [], {}):
                    continue
                is_unsup = str(ak).strip().lower() in unsupported_norm
                records.append(
                    ConstraintProvenanceRecord(
                        attribute=f"aspect:{ak}",
                        value=av,
                        source=ConstraintSource.USER_EXPLICIT,
                        status="unsupported" if is_unsup else "confirmed",
                        is_hard_constraint=not is_unsup,
                        task_id=task_id or c.get("current_task_id"),
                        updated_at=now,
                    ).to_dict()
                )

        # Include any unsupported filters not already represented above
        existing_attrs = {r["attribute"].lower().removeprefix("aspect:") for r in records}
        for u in (unsupported_filters or c.get("unsupported_filters") or []):
            u_name = str(u.get("name") or u.get("field") or u if isinstance(u, dict) else u).strip()
            if u_name and u_name.lower() not in existing_attrs:
                records.append(
                    ConstraintProvenanceRecord(
                        attribute=u_name,
                        value=u.get("value") if isinstance(u, dict) else True,
                        source=ConstraintSource.USER_EXPLICIT,
                        status="unsupported",
                        is_hard_constraint=False,
                        task_id=task_id or c.get("current_task_id"),
                        updated_at=now,
                    ).to_dict()
                )

        return records

    @classmethod
    def verify_listing(
        cls,
        item: Dict[str, Any],
        constraints: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Strictly classify a single listing as PASS, FAIL, or UNKNOWN against hard constraints."""
        c = constraints if isinstance(constraints, dict) else {}
        text_low, aspects_map = _listing_text_and_aspects(item)
        price = _extract_price(item)

        failed: List[str] = []
        unknown: List[str] = []
        verified: List[str] = []
        soft_matched: List[str] = []
        soft_missing: List[str] = []
        budget_status = "PASS"

        # 1. Budget / Price bounds (evaluated strictly against total price, NEVER as a spec aspect)
        p_max = c.get("price_max")
        if isinstance(p_max, (int, float)) and p_max > 0:
            if price is None:
                unknown.append("price_max")
                budget_status = "UNKNOWN"
            elif price > float(p_max) * 1.001:
                failed.append(f"price_max (${price:.2f} > ${float(p_max):.2f})")
                budget_status = "FAIL"
            else:
                verified.append("price_max")

        p_min = c.get("price_min")
        if isinstance(p_min, (int, float)) and p_min > 0:
            if price is None:
                unknown.append("price_min")
                if budget_status == "PASS":
                    budget_status = "UNKNOWN"
            elif price < float(p_min) * 0.999:
                failed.append(f"price_min (${price:.2f} < ${float(p_min):.2f})")
                budget_status = "FAIL"
            else:
                verified.append("price_min")

        # 2. Exclusions (hard FAIL if excluded term appears in listing title/aspects)
        for ex in (c.get("exclusions") or []):
            ex_term = str(ex.get("value") if isinstance(ex, dict) else ex).strip().lower()
            if ex_term and len(ex_term) >= 2 and re.search(rf"\b{re.escape(ex_term)}\b", text_low):
                failed.append(f"exclusion:{ex_term}")

        # 3. Brand check
        req_brand = str(c.get("brand") or "").strip().lower()
        if req_brand:
            item_brand = str(item.get("brand") or aspects_map.get("brand") or "").strip().lower()
            if item_brand:
                if req_brand in item_brand or item_brand in req_brand:
                    verified.append("brand")
                else:
                    failed.append(f"brand ({item_brand} != {req_brand})")
            elif re.search(rf"\b{re.escape(req_brand)}\b", text_low):
                verified.append("brand")
            else:
                unknown.append("brand")

        # 4. Hard dynamic aspect filters (zero hardcoding — works for any taxonomy aspect)
        _NON_ASPECT_KEYS = {"budget", "price", "price_max", "price_min", "max_price", "min_price", "currency", "use_case", "intended_use", "purpose", "sort"}
        aspect_filters = c.get("aspect_filters") or {}
        if isinstance(aspect_filters, dict):
            for ak, av in aspect_filters.items():
                ak_low = str(ak).strip().lower()
                if str(ak).startswith("_") or ak_low in _NON_ASPECT_KEYS:
                    continue
                vals = av if isinstance(av, (list, tuple, set)) else [av]
                norm_vals = [str(v).strip().lower() for v in vals if str(v).strip()]
                if not norm_vals:
                    continue
                item_asp_val = aspects_map.get(ak_low, "")
                if item_asp_val:
                    if any(nv in item_asp_val or item_asp_val in nv for nv in norm_vals):
                        verified.append(f"aspect:{ak}")
                    else:
                        failed.append(f"aspect:{ak} ({item_asp_val} not in {norm_vals})")
                elif any(re.search(rf"\b{re.escape(nv)}\b", text_low) for nv in norm_vals):
                    verified.append(f"aspect:{ak}")
                else:
                    unknown.append(f"aspect:{ak}")

        # 5. Soft preferences (NEVER reject a listing when missing; used for ranking & guidance)
        soft_prefs = c.get("soft_preferences") or {}
        if isinstance(soft_prefs, dict):
            for sk, sv in soft_prefs.items():
                sk_low = str(sk).strip().lower()
                if str(sk).startswith("_") or sk_low in _NON_ASPECT_KEYS:
                    continue
                vals = sv if isinstance(sv, (list, tuple, set)) else [sv]
                norm_vals = [str(v).strip().lower() for v in vals if str(v).strip()]
                if not norm_vals:
                    continue
                item_asp_val = aspects_map.get(sk_low, "")
                if (item_asp_val and any(nv in item_asp_val or item_asp_val in nv for nv in norm_vals)) or any(
                    re.search(rf"\b{re.escape(nv)}\b", text_low) for nv in norm_vals
                ):
                    soft_matched.append(f"{sk}")
                else:
                    soft_missing.append(f"{sk}")

        if failed:
            verdict = VerificationVerdict.FAIL
        elif unknown:
            verdict = VerificationVerdict.UNKNOWN
        else:
            verdict = VerificationVerdict.PASS

        return {
            "verdict": verdict.value,
            "budget_status": budget_status,
            "verified_constraints": verified,
            "unverified_constraints": unknown,
            "failed_constraints": failed,
            "soft_preference_matches": soft_matched,
            "soft_preference_missing": soft_missing,
        }

    @classmethod
    def audit_listings(
        cls,
        items: List[Dict[str, Any]],
        constraints: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Tag every listing with strict PASS/FAIL/UNKNOWN verdict and return summary counts."""
        passed: List[Dict[str, Any]] = []
        unknown: List[Dict[str, Any]] = []
        failed: List[Dict[str, Any]] = []

        for it in (items or []):
            if not isinstance(it, dict):
                continue
            audit = cls.verify_listing(it, constraints)
            it["verification_status"] = audit["verdict"]
            it["unverified_constraints"] = audit["unverified_constraints"]
            if audit["verdict"] == VerificationVerdict.PASS.value:
                passed.append(it)
            elif audit["verdict"] == VerificationVerdict.UNKNOWN.value:
                unknown.append(it)
            else:
                failed.append(it)

        return {
            "pass_items": passed,
            "unknown_items": unknown,
            "fail_items": failed,
            "summary": {
                "pass_count": len(passed),
                "unknown_count": len(unknown),
                "fail_count": len(failed),
            },
        }

    @staticmethod
    def format_unsupported_filter_notice(unsupported_filters: Optional[List[Any]]) -> str:
        """Build an honest user-facing notice so unsupported filters are never falsely claimed as applied."""
        if not unsupported_filters:
            return ""
        names: List[str] = []
        for u in unsupported_filters:
            label = str(u.get("name") or u.get("field") or u if isinstance(u, dict) else u).strip()
            if label and label not in names:
                names.append(label)
        if not names:
            return ""
        joined = ", ".join(names[:4])
        return (
            f"Note: eBay does not support direct server-side filtering for {joined}, "
            f"so those preferences were not enforced as strict filters."
        )
