"""Universal TaskContext model and scoped context management.

Provides transactional, concurrency-safe propagation of task identity
across pipeline stages, background workers, and memory stores.
Eliminates process-level global state as an authority for active user tasks.
"""

from __future__ import annotations

import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, Literal, Optional
from contextlib import contextmanager

TaskStatus = Literal["ACTIVE", "SUSPENDED", "COMPLETED", "FAILED"]

_CURRENT_TASK_CONTEXT: ContextVar[Optional["TaskContext"]] = ContextVar(
    "current_task_context", default=None
)


@dataclass
class TaskContext:
    """Explicit, immutable/versioned identity of an active or suspended shopping task."""

    conversation_id: str
    task_id: str
    task_version: int = 1
    idempotency_key: Optional[str] = None
    product_identity: Optional[str] = None
    category_id: Optional[str] = None
    category_name: Optional[str] = None
    status: TaskStatus = "ACTIVE"
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    constraints: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize context for transport or logging."""
        return {
            "conversation_id": self.conversation_id,
            "task_id": self.task_id,
            "task_version": self.task_version,
            "idempotency_key": self.idempotency_key,
            "product_identity": self.product_identity,
            "category_id": self.category_id,
            "category_name": self.category_name,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "constraints": dict(self.constraints),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TaskContext":
        """Deserialize context from database or message headers."""
        return cls(
            conversation_id=str(data.get("conversation_id", "")),
            task_id=str(data.get("task_id", "")),
            task_version=int(data.get("task_version", 1)),
            idempotency_key=data.get("idempotency_key"),
            product_identity=data.get("product_identity"),
            category_id=data.get("category_id"),
            category_name=data.get("category_name"),
            status=data.get("status", "ACTIVE"),
            created_at=float(data.get("created_at", time.time())),
            updated_at=float(data.get("updated_at", time.time())),
            constraints=dict(data.get("constraints", {})),
            metadata=dict(data.get("metadata", {})),
        )

    def bump_version(self) -> int:
        """Increment optimistic concurrency counter."""
        self.task_version += 1
        self.updated_at = time.time()
        return self.task_version

    def touch(self) -> None:
        """Update last active timestamp."""
        self.updated_at = time.time()


def get_current_task_context() -> Optional[TaskContext]:
    """Retrieve the currently bound TaskContext in the active async/thread scope."""
    return _CURRENT_TASK_CONTEXT.get()


@contextmanager
def bind_task_context(ctx: TaskContext) -> Iterator[TaskContext]:
    """Context manager to bind a TaskContext to the active execution scope."""
    token = _CURRENT_TASK_CONTEXT.set(ctx)
    try:
        yield ctx
    finally:
        _CURRENT_TASK_CONTEXT.reset(token)
