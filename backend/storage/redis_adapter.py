"""Redis Cache and Session Adapter with Resilient Local-Fallback.

Implements the Ephemeral Storage Layer of the Hybrid Architecture (Blueprint Section 3 & 6):
- Connects to Redis when REDIS_URL is configured (e.g. redis://localhost:6379/0).
- Stores normalized Browse candidate products, shared Taxonomy aspects, and 20-minute sliding sessions.
- Automatically falls back to SQLite WAL cache tables (cache_entries, taxonomy_cache, active_sessions)
  when Redis is offline or not configured, ensuring zero interruption during local development or network splits.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

from artemis.core.logger import get_logger

logger = get_logger("redis_adapter")


class RedisCacheAdapter:
    """Production-grade Redis adapter with seamless SQLite fallback."""

    def __init__(
        self,
        redis_url: Optional[str] = None,
        fallback_store: Optional[Any] = None,
    ) -> None:
        self.redis_url = redis_url or os.getenv("REDIS_URL")
        self._fallback_store = fallback_store
        self._client: Optional[Any] = None
        self._is_available: bool = False
        self._init_client()

    def _init_client(self) -> None:
        """Attempt to establish connection to Redis."""
        if not self.redis_url:
            self._is_available = False
            return

        try:
            import redis
            client = redis.from_url(
                self.redis_url,
                protocol=2,
                socket_timeout=2.0,
                socket_connect_timeout=2.0,
                decode_responses=True,
            )
            client.ping()
            self._client = client
            self._is_available = True
            logger.info(f"Connected to Redis cache at {self.redis_url}")
        except Exception as e:
            logger.debug(f"Redis not available ({e}); using resilient local cache fallback")
            self._client = None
            self._is_available = False

    @property
    def is_redis_available(self) -> bool:
        """Check if Redis connection is currently active (without per-call network PING)."""
        if not self._is_available or self._client is None:
            return False
        retry_after = getattr(self, "_retry_after", 0.0)
        if retry_after and time.time() < retry_after:
            return False
        return True

    def _mark_redis_degraded(self, err: Exception) -> None:
        self._retry_after = time.time() + 30.0
        logger.warning(f"Redis temporarily unavailable ({err}); backing off 30s to DB cache")

    def get(self, namespace: str, key: str) -> Optional[Any]:
        """Retrieve a value by namespace and key."""
        full_key = f"{namespace}:{key}"
        if self.is_redis_available:
            try:
                raw = self._client.get(full_key)
                if raw is not None:
                    return json.loads(raw)
                # Cache miss in Redis -> fall through to persistent DB cache
            except Exception as e:
                self._mark_redis_degraded(e)

        # Fallback directly to DB table (never re-enter cache_get to avoid recursion)
        if self._fallback_store:
            if hasattr(self._fallback_store, "_db_cache_get"):
                return self._fallback_store._db_cache_get(namespace, key)
            return self._fallback_store.cache_get(namespace, key)
        return None

    def set(self, namespace: str, key: str, value: Any, ttl_seconds: int = 1200) -> None:
        """Store a value with rolling TTL (default: 20 minutes = 1200s)."""
        full_key = f"{namespace}:{key}"
        serialized = json.dumps(value, sort_keys=True, default=str)

        if self.is_redis_available:
            try:
                self._client.set(full_key, serialized, ex=int(ttl_seconds))
            except Exception as e:
                self._mark_redis_degraded(e)

        # Write-through to persistent DB cache so restarts / Redis drops never lose data
        if self._fallback_store:
            if hasattr(self._fallback_store, "_db_cache_put"):
                self._fallback_store._db_cache_put(namespace, key, value, ttl_seconds=float(ttl_seconds))
            else:
                self._fallback_store.cache_put(namespace, key, value, ttl_seconds=float(ttl_seconds))

    def delete(self, namespace: str, key: str) -> None:
        """Remove a cached entry."""
        full_key = f"{namespace}:{key}"
        if self.is_redis_available:
            try:
                self._client.delete(full_key)
            except Exception as e:
                self._mark_redis_degraded(e)

        if self._fallback_store:
            if hasattr(self._fallback_store, "_db_cache_delete"):
                self._fallback_store._db_cache_delete(namespace, key)
            else:
                self._fallback_store.cache_delete(namespace, key)

    def touch_session(
        self,
        session_id: str,
        user_id: str,
        conversation_id: str,
        active_task_id: Optional[str] = None,
        ttl_seconds: int = 1200,
    ) -> Dict[str, Any]:
        """Update active session sliding expiration (20-minute window)."""
        session_payload = {
            "session_id": session_id,
            "user_id": user_id,
            "conversation_id": conversation_id,
            "active_task_id": active_task_id,
            "last_activity_at": time.time(),
            "expires_at": time.time() + ttl_seconds,
        }
        self.set("session", session_id, session_payload, ttl_seconds=ttl_seconds)

        # Also touch in fallback store to guarantee multi-layer persistence
        if self._fallback_store:
            self._fallback_store.create_or_touch_session(
                session_id=session_id,
                user_id=user_id,
                conversation_id=conversation_id,
                active_task_id=active_task_id,
                ttl_seconds=float(ttl_seconds),
            )
        return session_payload

    def is_session_expired(self, session_id: str) -> bool:
        """Check if an active session has expired."""
        sess = self.get("session", session_id)
        if not sess:
            if self._fallback_store:
                row = self._fallback_store.get_session(session_id)
                if row and float(row.get("expires_at") or 0) > time.time():
                    return False
            return True
        return float(sess.get("expires_at") or 0) <= time.time()


_redis_cache_singleton: Optional["RedisCacheAdapter"] = None


def get_redis_cache() -> "RedisCacheAdapter":
    """Process-wide Redis cache instance (Redis-first with SQLite fallback).

    Shared ephemeral layer for browse candidates, taxonomy aspects and
    sliding sessions. Falls back to the BlueprintStore cache tables when
    Redis is offline / not configured.
    """
    global _redis_cache_singleton
    if _redis_cache_singleton is None:
        try:
            from backend.memory.store import get_store

            _redis_cache_singleton = RedisCacheAdapter(fallback_store=get_store())
        except Exception:
            _redis_cache_singleton = RedisCacheAdapter()
    return _redis_cache_singleton

