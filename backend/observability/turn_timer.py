"""Structured per-stage turn latency instrumentation for ARTEMIS.

Records millisecond timings for each pipeline stage (DB read/write, Redis cache,
LLM calls, eBay Taxonomy/Browse, validation/ranking, and total turn latency)
and emits a structured log event per turn.
"""

from __future__ import annotations

import contextlib
import json
import time
from typing import Any, Dict, Iterator, Optional


class TurnTimer:
    """Lightweight per-turn stage latency tracker."""

    def __init__(self, turn_id: str = "") -> None:
        self.turn_id = turn_id
        self._start = time.perf_counter()
        self.stages_ms: Dict[str, float] = {}
        self.meta: Dict[str, Any] = {}

    @contextlib.contextmanager
    def stage(self, name: str) -> Iterator[None]:
        t0 = time.perf_counter()
        try:
            yield
        finally:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            self.stages_ms[name] = round(self.stages_ms.get(name, 0.0) + elapsed, 2)

    def record(self, name: str, elapsed_ms: float) -> None:
        self.stages_ms[name] = round(self.stages_ms.get(name, 0.0) + float(elapsed_ms), 2)

    def set_meta(self, key: str, value: Any) -> None:
        self.meta[key] = value

    def summary(self) -> Dict[str, Any]:
        total_ms = round((time.perf_counter() - self._start) * 1000.0, 2)
        out: Dict[str, Any] = {
            "turn_id": self.turn_id,
            "total_ms": total_ms,
            "stages_ms": dict(self.stages_ms),
        }
        if self.meta:
            out["meta"] = dict(self.meta)
        return out

    def emit(self, logger: Any, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = self.summary()
        if extra:
            payload.update(extra)
        try:
            logger.info(f"[TURN_LATENCY] {json.dumps(payload, default=str)}")
        except Exception:
            pass
        return payload
