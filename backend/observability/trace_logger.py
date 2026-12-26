import json
import time
import uuid
from typing import Any, Dict, List, Optional
from artemis.core.logger import get_logger

logger = get_logger("trace_logger")

class SearchTraceRecord:
    def __init__(self, trace_id: Optional[str] = None, user_id: Optional[str] = None):
        self.trace_id = trace_id or str(uuid.uuid4())[:8]
        self.user_id: Optional[str] = user_id
        self.created_at = time.time()
        self.user_query: str = ""
        self.canonical_intent: Optional[Dict[str, Any]] = None
        self.resolved_category: Optional[Dict[str, Any]] = None
        self.compiled_request: Optional[Dict[str, Any]] = None
        self.constraint_report: List[Dict[str, Any]] = []
        self.execution_stats: Dict[str, Any] = {}
        self.error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "user_id": self.user_id,
            "created_at": self.created_at,
            "user_query": self.user_query,
            "canonical_intent": self.canonical_intent,
            "resolved_category": self.resolved_category,
            "compiled_request": self.compiled_request,
            "constraint_report": self.constraint_report,
            "execution_stats": self.execution_stats,
            "error": self.error,
        }

class TraceLogger:
    """Records and retains end-to-end execution traces for mission control observability.

    Uses shared Redis lists when Redis is available for multi-worker consistency,
    falling back seamlessly to in-memory retention when Redis is offline.
    """

    _REDIS_GLOBAL_KEY = "artemis:obs:traces:global"
    _REDIS_USER_PREFIX = "artemis:obs:traces:user:"
    _REDIS_TRACE_PREFIX = "artemis:obs:trace:"
    _MAX_TRACES = 100

    _traces: List[Dict[str, Any]] = []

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
    def record_trace(cls, record: SearchTraceRecord) -> Dict[str, Any]:
        from backend.observability.diagnostic_run import redact
        data = redact(record.to_dict())
        cls._traces.append(data)
        if len(cls._traces) > cls._MAX_TRACES:
            cls._traces.pop(0)

        r = cls._get_redis()
        if r is not None:
            try:
                serialized = json.dumps(data, default=str)
                pipe = r.pipeline()
                pipe.lpush(cls._REDIS_GLOBAL_KEY, serialized)
                pipe.ltrim(cls._REDIS_GLOBAL_KEY, 0, cls._MAX_TRACES - 1)
                if data.get("user_id"):
                    ukey = f"{cls._REDIS_USER_PREFIX}{str(data['user_id'])}"
                    pipe.lpush(ukey, serialized)
                    pipe.ltrim(ukey, 0, cls._MAX_TRACES - 1)
                if data.get("trace_id"):
                    pipe.set(f"{cls._REDIS_TRACE_PREFIX}{data['trace_id']}", serialized, ex=86400)
                pipe.execute()
            except Exception:
                pass

        logger.info(f"Recorded Trace [{record.trace_id}]: Constraints={len(record.constraint_report)}")
        return data

    @classmethod
    def get_recent_traces(cls, limit: int = 20, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        r = cls._get_redis()
        if r is not None:
            try:
                key = f"{cls._REDIS_USER_PREFIX}{str(user_id)}" if user_id is not None else cls._REDIS_GLOBAL_KEY
                raw_items = r.lrange(key, 0, max(0, int(limit) - 1)) or []
                parsed = [json.loads(x) for x in raw_items]
                parsed.reverse()
                return parsed
            except Exception:
                pass

        if user_id is not None:
            filtered = [t for t in cls._traces if isinstance(t, dict) and t.get("user_id") == str(user_id)]
            return filtered[-limit:]
        return cls._traces[-limit:]

    @classmethod
    def get_trace(cls, trace_id: str) -> Optional[Dict[str, Any]]:
        r = cls._get_redis()
        if r is not None:
            try:
                raw = r.get(f"{cls._REDIS_TRACE_PREFIX}{trace_id}")
                if raw:
                    return json.loads(raw)
            except Exception:
                pass
        for t in reversed(cls._traces):
            if t.get("trace_id") == trace_id:
                return t
        return None
