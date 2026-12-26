import time
from typing import Any, Dict, List, Optional


class QualityMetrics:
    """Aggregates system performance, constraint enforcement, and search quality metrics (global + per-buyer).

    Uses shared Redis hashes when Redis is available for multi-worker consistency,
    falling back seamlessly to in-memory counters for offline/single-process runs.
    """

    _REDIS_GLOBAL_KEY = "artemis:obs:metrics:global"
    _REDIS_USER_PREFIX = "artemis:obs:metrics:user:"

    _total_searches: int = 0
    _total_constraints: int = 0
    _applied_constraints: int = 0
    _verified_constraints: int = 0
    _unsupported_constraints: int = 0
    _total_latency_ms: float = 0.0
    _per_user: Dict[str, Dict[str, Any]] = {}

    @classmethod
    def _get_redis(cls) -> Optional[Any]:
        try:
            from backend.storage.redis_adapter import get_redis_cache
            rc = get_redis_cache()
            if rc and rc.is_redis_available and rc._client is not None:
                return rc._client
        except Exception:
            pass
        return None

    @classmethod
    def _empty_bucket(cls) -> Dict[str, Any]:
        return {
            "total_searches": 0,
            "total_constraints": 0,
            "applied_constraints": 0,
            "verified_constraints": 0,
            "unsupported_constraints": 0,
            "total_latency_ms": 0.0,
        }

    @classmethod
    def record_search(cls, latency_ms: float, constraint_report: List[Dict[str, Any]], user_id: Optional[str] = None):
        delta_total_c = 0
        delta_app_c = 0
        delta_ver_c = 0
        delta_unsup_c = 0

        for c in constraint_report:
            delta_total_c += 1
            status = c.get("status")
            if status == "Verified":
                delta_ver_c += 1
                delta_app_c += 1
            elif status in {"Applied", "Local"}:
                delta_app_c += 1
            elif status == "Unsupported":
                delta_unsup_c += 1

        # Update in-memory counters (always kept in sync as fallback)
        cls._total_searches += 1
        cls._total_latency_ms += float(latency_ms)
        cls._total_constraints += delta_total_c
        cls._applied_constraints += delta_app_c
        cls._verified_constraints += delta_ver_c
        cls._unsupported_constraints += delta_unsup_c

        if user_id:
            uid = str(user_id)
            bucket = cls._per_user.setdefault(uid, cls._empty_bucket())
            bucket["total_searches"] += 1
            bucket["total_latency_ms"] += float(latency_ms)
            bucket["total_constraints"] += delta_total_c
            bucket["applied_constraints"] += delta_app_c
            bucket["verified_constraints"] += delta_ver_c
            bucket["unsupported_constraints"] += delta_unsup_c

        # Atomic shared Redis hash increments for multi-worker consistency
        r = cls._get_redis()
        if r is not None:
            try:
                keys = [cls._REDIS_GLOBAL_KEY]
                if user_id:
                    keys.append(f"{cls._REDIS_USER_PREFIX}{str(user_id)}")
                pipe = r.pipeline()
                for k in keys:
                    pipe.hincrby(k, "total_searches", 1)
                    pipe.hincrbyfloat(k, "total_latency_ms", float(latency_ms))
                    if delta_total_c:
                        pipe.hincrby(k, "total_constraints", delta_total_c)
                    if delta_app_c:
                        pipe.hincrby(k, "applied_constraints", delta_app_c)
                    if delta_ver_c:
                        pipe.hincrby(k, "verified_constraints", delta_ver_c)
                    if delta_unsup_c:
                        pipe.hincrby(k, "unsupported_constraints", delta_unsup_c)
                pipe.execute()
            except Exception:
                pass

    @classmethod
    def get_summary(cls, user_id: Optional[str] = None) -> Dict[str, Any]:
        r = cls._get_redis()
        if r is not None:
            try:
                key = f"{cls._REDIS_USER_PREFIX}{str(user_id)}" if user_id is not None else cls._REDIS_GLOBAL_KEY
                raw = r.hgetall(key) or {}
                total_s = int(raw.get("total_searches", 0))
                total_c = int(raw.get("total_constraints", 0))
                app_c = int(raw.get("applied_constraints", 0))
                ver_c = int(raw.get("verified_constraints", 0))
                unsup_c = int(raw.get("unsupported_constraints", 0))
                lat = float(raw.get("total_latency_ms", 0.0))
                avg_latency = round(lat / max(1, total_s), 1)
                app_rate = round((app_c / max(1, total_c)) * 100, 1)
                ver_rate = round((ver_c / max(1, total_c)) * 100, 1)
                return {
                    "total_searches": total_s,
                    "average_latency_ms": avg_latency,
                    "total_constraints_processed": total_c,
                    "constraint_application_rate_pct": app_rate,
                    "constraint_verification_rate_pct": ver_rate,
                    "unsupported_constraints_count": unsup_c,
                }
            except Exception:
                pass

        if user_id is not None:
            b = cls._per_user.get(str(user_id)) or cls._empty_bucket()
            total_s = b["total_searches"]
            total_c = b["total_constraints"]
            app_c = b["applied_constraints"]
            ver_c = b["verified_constraints"]
            unsup_c = b["unsupported_constraints"]
            lat = b["total_latency_ms"]
        else:
            total_s = cls._total_searches
            total_c = cls._total_constraints
            app_c = cls._applied_constraints
            ver_c = cls._verified_constraints
            unsup_c = cls._unsupported_constraints
            lat = cls._total_latency_ms

        avg_latency = round(lat / max(1, total_s), 1)
        app_rate = round((app_c / max(1, total_c)) * 100, 1)
        ver_rate = round((ver_c / max(1, total_c)) * 100, 1)

        return {
            "total_searches": total_s,
            "average_latency_ms": avg_latency,
            "total_constraints_processed": total_c,
            "constraint_application_rate_pct": app_rate,
            "constraint_verification_rate_pct": ver_rate,
            "unsupported_constraints_count": unsup_c,
        }
