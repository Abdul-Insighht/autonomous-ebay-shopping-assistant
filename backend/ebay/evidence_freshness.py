"""Freshness-tagged search evidence & deduplication policy for ARTEMIS.

Ensures eBay Browse API calls are driven strictly by requirement changes and
evidence freshness (not turn numbers):
- Deterministic SHA-256 fingerprint over normalized query + category + active filters.
- Automatic cache invalidation whenever a buyer changes budget, condition,
  brand, aspect filters, or sort order, or when evidence exceeds TTL.
- Zero-duplicate reuse when fresh evidence already satisfies the exact query
  fingerprint or when catalog_intelligence already provides aspect distributions.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, Optional

DEFAULT_EVIDENCE_TTL_SECONDS = 900.0  # 15 minutes


class EvidenceFreshnessPolicy:
    """Universal, zero-hardcoding freshness & deduplication policy."""

    _FINGERPRINT_FIELDS = (
        "price_min",
        "price_max",
        "currency",
        "brand",
        "conditions",
        "aspect_filters",
        "buying_option",
        "free_shipping",
        "returns_accepted",
        "sort",
        "exclusions",
    )

    @classmethod
    def compute_fingerprint(
        cls,
        query: str,
        category_id: Optional[str] = None,
        constraints: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Compute a deterministic fingerprint for (query, category, active constraints)."""
        c = constraints if isinstance(constraints, dict) else {}
        norm_filters: Dict[str, Any] = {}
        for k in cls._FINGERPRINT_FIELDS:
            v = c.get(k)
            if v in (None, "", [], {}):
                continue
            if isinstance(v, list):
                norm_filters[k] = sorted(str(x).strip().lower() for x in v if str(x).strip())
            elif isinstance(v, dict):
                norm_filters[k] = {
                    str(dk).strip().lower(): (
                        sorted(str(iv).strip().lower() for iv in dv)
                        if isinstance(dv, (list, tuple, set))
                        else str(dv).strip().lower()
                    )
                    for dk, dv in sorted(v.items())
                    if dv not in (None, "", [], {})
                }
            elif isinstance(v, str):
                norm_filters[k] = v.strip().lower()
            else:
                norm_filters[k] = v

        canonical = {
            "q": " ".join(str(query or "").strip().lower().split()),
            "cat": str(category_id or c.get("category_id") or "").strip(),
            "filters": norm_filters,
        }
        raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    @classmethod
    def is_evidence_fresh(
        cls,
        evidence: Optional[Dict[str, Any]],
        expected_fingerprint: str,
        *,
        expected_task_id: Optional[str] = None,
        require_task_owned: bool = False,
        max_age_seconds: float = DEFAULT_EVIDENCE_TTL_SECONDS,
        now: Optional[float] = None,
    ) -> bool:
        """Return True iff evidence has items, matches the exact task & fingerprint, and is within TTL."""
        if not isinstance(evidence, dict):
            return False
        if require_task_owned and evidence.get("evidence_scope") == "shared_catalog":
            return False
        ev_tid = evidence.get("task_id")
        if expected_task_id and str(ev_tid or "") != str(expected_task_id):
            return False
        items = evidence.get("items") or evidence.get("cached_items") or []
        if not items:
            return False
        ev_fp = str(evidence.get("fingerprint") or "").strip()
        if not ev_fp or ev_fp != expected_fingerprint:
            return False
        ts = evidence.get("source_fetched_at") or evidence.get("fetched_at") or evidence.get("timestamp")
        if ts is None:
            return False
        try:
            age = (now if now is not None else time.time()) - float(ts)
        except (TypeError, ValueError):
            return False
        return 0.0 <= age <= max_age_seconds

    @classmethod
    def hydrate_evidence_from_catalog_intel(
        cls,
        active_state: Dict[str, Any],
        target_query: str,
        *,
        max_age_seconds: float = DEFAULT_EVIDENCE_TTL_SECONDS,
        now: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Promote fresh catalog_intelligence into search_evidence while preserving true provenance & timestamp.

        Never fabricates a new fetched_at timestamp, never promotes stale/undated shared cache data,
        and explicitly distinguishes shared_catalog evidence from task_owned search evidence.
        """
        if not isinstance(active_state, dict):
            return None
        intel = active_state.get("catalog_intelligence")
        if not isinstance(intel, dict):
            return None
        aspects = intel.get("aspect_distributions") or {}
        sample_items = intel.get("sample_items") or []
        if not aspects and not sample_items:
            return None

        # Preserve original timestamp — refuse to promote undated or stale catalog cache
        orig_ts = intel.get("source_fetched_at") or intel.get("fetched_at") or intel.get("timestamp")
        if orig_ts is None:
            return None
        try:
            orig_ts_f = float(orig_ts)
            age = (now if now is not None else time.time()) - orig_ts_f
        except (TypeError, ValueError):
            return None
        if age < 0.0 or age > max_age_seconds:
            return None

        cur_tid = active_state.get("current_task_id") or active_state.get("task_id")
        src_tid = intel.get("source_task_id") or intel.get("task_id")
        is_task_owned = bool(cur_tid and src_tid and str(src_tid) == str(cur_tid))

        cat_id = active_state.get("category_id") or intel.get("category_id")
        fp = cls.compute_fingerprint(target_query, cat_id, active_state)
        src_fp = intel.get("source_fingerprint") or intel.get("fingerprint") or fp

        return {
            "task_id": cur_tid if is_task_owned else None,
            "source_task_id": src_tid,
            "source_fingerprint": src_fp,
            "evidence_scope": "task_owned" if is_task_owned else "shared_catalog",
            "query": target_query,
            "category_id": cat_id,
            "items": sample_items,
            "cached_items": sample_items,
            "raw_count": len(sample_items),
            "verified_count": len(sample_items),
            "aspects": aspects,
            "aspect_distributions": aspects,
            "popular_brands": intel.get("popular_brands") or [],
            "price_stats": intel.get("price_stats") or {},
            "fingerprint": fp,
            "source_fetched_at": orig_ts_f,
            "fetched_at": orig_ts_f,
            "timestamp": orig_ts_f,
            "source": "catalog_intelligence_promoted",
        }

    @classmethod
    async def targeted_hydrate_items(
        cls,
        cached_items: list,
        ebay_client: Any,
        *,
        refresh: bool = False,
        max_items: int = 5,
    ) -> Optional[Dict[str, Any]]:
        """Execute targeted getItem hydration/refresh for STALE or PARTIALLY_SUFFICIENT evidence.

        Avoids triggering a full Browse API search when cached candidate item IDs can be
        refreshed or hydrated directly via eBay's getItem endpoint.
        """
        import asyncio

        candidates = [it for it in (cached_items or []) if isinstance(it, dict)]
        target_pairs = []
        seen = set()
        for it in candidates:
            iid = str(it.get("itemId") or it.get("item_id") or it.get("ebay_item_id") or "").strip()
            if iid and iid not in seen:
                seen.add(iid)
                target_pairs.append((iid, it))
            if len(target_pairs) >= max_items:
                break

        if not target_pairs or not hasattr(ebay_client, "get_item"):
            return None

        async def _fetch_one(iid: str, base_item: Dict[str, Any]):
            try:
                detail = await ebay_client.get_item(iid, refresh=refresh)
                if isinstance(detail, dict) and (detail.get("itemId") or detail.get("title")):
                    merged = {**base_item, **detail}
                    merged["hydrated_via"] = "get_item_refresh" if refresh else "get_item_hydration"
                    return iid, merged
            except Exception:
                return iid, None
            return iid, None

        fetched = await asyncio.gather(*(_fetch_one(iid, base) for iid, base in target_pairs))
        hydrated_items = [item for _, item in fetched if item is not None]
        hydrated_ids = [iid for iid, item in fetched if item is not None]
        if not hydrated_items:
            return None

        now_ts = time.time()
        return {
            "items": hydrated_items,
            "raw_count": len(hydrated_items),
            "verified_count": len(hydrated_items),
            "hydrated_ids": hydrated_ids,
            "is_live_api": True,
            "source": "targeted_get_item_refresh" if refresh else "targeted_get_item_hydration",
            "fetched_at": now_ts,
        }
