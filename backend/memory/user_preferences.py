"""Long-term user memory per the Database and Memory Implementation Blueprint.

Layer 2 of the recommended hybrid architecture: explicit and inferred user
preferences live in the persistent ``user_preferences`` table, separately from
temporary shopping-task constraints and ephemeral product context.

Rules implemented:

- Explicit user statements create/update explicit preferences (USER_STATED).
- Preferences carry a dedicated scope (e.g. 'global', 'laptop', 'camera') to avoid
  cross-category pollution.
- Task-specific shopping requirements are task constraints, not permanent memory.
- Inferred preferences (BEHAVIORAL_INFERENCE) carry lower trust and may expire.
- Explicit preferences always outrank inferred preferences for the same key and scope.
- A newer explicit correction supersedes older inferred/expired records.
- Preferences may expire; expired or forgotten records are not retrieved.

The module keeps the original public function/class API while delegating storage
to :class:`backend.memory.store.BlueprintStore`. That means preferences survive a
process restart instead of living only in a Python dictionary.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

EXPLICIT = "EXPLICIT"
INFERRED = "INFERRED"

PROVENANCE_USER_STATED = "USER_STATED"
PROVENANCE_USER_CONFIRMED = "USER_CONFIRMED"
PROVENANCE_BEHAVIORAL_INFERENCE = "BEHAVIORAL_INFERENCE"
PROVENANCE_IMPORTED = "IMPORTED"

STATUS_ACTIVE = "ACTIVE"
STATUS_SUPERSEDED = "SUPERSEDED"
STATUS_FORGOTTEN = "FORGOTTEN"
STATUS_EXPIRED = "EXPIRED"

VALID_PREF_TYPES = (EXPLICIT, INFERRED)
VALID_PROVENANCES = (
    PROVENANCE_USER_STATED,
    PROVENANCE_USER_CONFIRMED,
    PROVENANCE_BEHAVIORAL_INFERENCE,
    PROVENANCE_IMPORTED,
)
VALID_STATUSES = (STATUS_ACTIVE, STATUS_SUPERSEDED, STATUS_FORGOTTEN, STATUS_EXPIRED)


def _serialize_value(value: Any) -> str:
    """Keep string values verbatim; JSON-encode structured values."""
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, default=str)


class UserPreference:
    """Normalized long-term user preference record with scope separation."""

    def __init__(
        self,
        user_id: str,
        preference_key: str,
        preference_value_json: Any,
        scope: str = "global",
        preference_type: str = EXPLICIT,
        provenance: str = PROVENANCE_USER_STATED,
        confidence: float = 1.0,
        status: str = STATUS_ACTIVE,
        source_message_id: Optional[str] = None,
        created_at: Optional[str] = None,
        updated_at: Optional[str] = None,
        last_confirmed_at: Optional[str] = None,
        expires_at: Optional[str] = None,
    ) -> None:
        self.user_id = user_id
        self.preference_key = preference_key
        self.scope = str(scope or "global").strip().lower()
        self.preference_value_json = _serialize_value(preference_value_json)
        self.preference_type = preference_type if preference_type in VALID_PREF_TYPES else EXPLICIT
        self.provenance = provenance if provenance in VALID_PROVENANCES else PROVENANCE_USER_STATED
        self.confidence = float(confidence)
        self.status = status if status in VALID_STATUSES else STATUS_ACTIVE
        self.source_message_id = source_message_id
        self.created_at = created_at
        self.updated_at = updated_at
        self.last_confirmed_at = last_confirmed_at
        self.expires_at = expires_at

    @classmethod
    def from_dict(cls, record: Dict[str, Any]) -> "UserPreference":
        return cls(
            user_id=record.get("user_id"),
            preference_key=record.get("preference_key"),
            preference_value_json=record.get("preference_value_json"),
            scope=record.get("scope") or "global",
            preference_type=record.get("preference_type") or EXPLICIT,
            provenance=record.get("provenance") or PROVENANCE_USER_STATED,
            confidence=record.get("confidence") if record.get("confidence") is not None else 1.0,
            status=record.get("status") or STATUS_ACTIVE,
            source_message_id=record.get("source_message_id"),
            created_at=record.get("created_at"),
            updated_at=record.get("updated_at"),
            last_confirmed_at=record.get("last_confirmed_at"),
            expires_at=record.get("expires_at"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "user_id": self.user_id,
            "preference_key": self.preference_key,
            "scope": self.scope,
            "preference_value_json": self.preference_value_json,
            "preference_type": self.preference_type,
            "provenance": self.provenance,
            "confidence": self.confidence,
            "status": self.status,
            "source_message_id": self.source_message_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_confirmed_at": self.last_confirmed_at,
            "expires_at": self.expires_at,
        }


class UserPreferenceStore:
    """Persistent registry of long-term user preferences with blueprint semantics."""

    def __init__(self, store=None) -> None:
        self._store = store

    @property
    def store(self):
        if self._store is not None:
            return self._store
        from backend.memory.store import get_store

        return get_store()

    def _resolve_user_id(self, user_id: str) -> str:
        external = str(user_id or "").strip()
        if not external:
            raise ValueError("user_id is required")
        return self.store.get_or_create_user(external)["id"]

    def record(self, preference: UserPreference) -> UserPreference:
        payload = preference.to_dict()
        payload["user_id"] = self._resolve_user_id(preference.user_id)
        record = self.store.insert_preference(payload)
        return UserPreference.from_dict(record)

    def update(
        self,
        user_id: str,
        preference_key: str,
        preference_value_json: Any,
        scope: str = "global",
        preference_type: str = EXPLICIT,
        provenance: str = PROVENANCE_USER_CONFIRMED,
        confidence: float = 1.0,
        source_message_id: Optional[str] = None,
        expires_at: Optional[str] = None,
    ) -> Optional[UserPreference]:
        record = self.store.update_preference(
            {
                "user_id": self._resolve_user_id(user_id),
                "preference_key": preference_key,
                "scope": scope,
                "preference_value_json": _serialize_value(preference_value_json),
                "preference_type": preference_type,
                "provenance": provenance,
                "confidence": confidence,
                "source_message_id": source_message_id,
                "expires_at": expires_at,
            }
        )
        return UserPreference.from_dict(record) if record else None

    def forget(self, user_id: str, preference_key: str, scope: Optional[str] = None) -> bool:
        return self.store.forget_preference(
            self._resolve_user_id(user_id), preference_key, scope=scope
        )

    def get(self, user_id: str, preference_key: str, scope: Optional[str] = None) -> Optional[UserPreference]:
        record = self.store.get_preference(
            self._resolve_user_id(user_id), preference_key, scope=scope
        )
        return UserPreference.from_dict(record) if record else None

    def get_relevant(
        self, user_id: str, task_context: Optional[Dict[str, Any]] = None
    ) -> List[UserPreference]:
        relevant_keys = None
        category = None
        if task_context is not None:
            relevant_keys = (
                task_context.get("preference_keys")
                or task_context.get("preference_relevance")
                or task_context.get("relevant_preference_keys")
            )
            category = task_context.get("category") or task_context.get("category_name") or task_context.get("scope")
        records = self.store.get_relevant_preferences(
            self._resolve_user_id(user_id), category=category, relevant_keys=relevant_keys
        )
        return [UserPreference.from_dict(r) for r in records]


USER_PREFERENCE_STORE = UserPreferenceStore()


def record_preference(
    user_id: str,
    preference_key: str,
    preference_value_json: Any,
    scope: str = "global",
    preference_type: str = EXPLICIT,
    provenance: str = PROVENANCE_USER_STATED,
    confidence: float = 1.0,
    source_message_id: Optional[str] = None,
    status: str = STATUS_ACTIVE,
    expires_at: Optional[str] = None,
) -> UserPreference:
    return USER_PREFERENCE_STORE.record(
        UserPreference(
            user_id,
            preference_key,
            preference_value_json,
            scope=scope,
            preference_type=preference_type,
            provenance=provenance,
            confidence=confidence,
            status=status,
            source_message_id=source_message_id,
            expires_at=expires_at,
        )
    )


def record_inferred_preference(
    user_id: str,
    preference_key: str,
    preference_value_json: Any,
    confidence: float,
    scope: str = "global",
    source_message_id: Optional[str] = None,
    expires_at: Optional[str] = None,
) -> UserPreference:
    return USER_PREFERENCE_STORE.record(
        UserPreference(
            user_id,
            preference_key,
            preference_value_json,
            scope=scope,
            preference_type=INFERRED,
            provenance=PROVENANCE_BEHAVIORAL_INFERENCE,
            confidence=confidence,
            source_message_id=source_message_id,
            expires_at=expires_at,
        )
    )


def update_preference(
    user_id: str,
    preference_key: str,
    preference_value_json: Any,
    scope: str = "global",
    preference_type: str = EXPLICIT,
    provenance: str = PROVENANCE_USER_CONFIRMED,
    confidence: float = 1.0,
    source_message_id: Optional[str] = None,
    expires_at: Optional[str] = None,
) -> Optional[UserPreference]:
    return USER_PREFERENCE_STORE.update(
        user_id,
        preference_key,
        preference_value_json,
        scope=scope,
        preference_type=preference_type,
        provenance=provenance,
        confidence=confidence,
        source_message_id=source_message_id,
        expires_at=expires_at,
    )


def forget_preference(user_id: str, preference_key: str, scope: Optional[str] = None) -> bool:
    return USER_PREFERENCE_STORE.forget(user_id, preference_key, scope=scope)


def get_preference(user_id: str, preference_key: str, scope: Optional[str] = None) -> Optional[UserPreference]:
    return USER_PREFERENCE_STORE.get(user_id, preference_key, scope=scope)


def get_relevant_preferences(
    user_id: str, task_context: Optional[Dict[str, Any]] = None
) -> List[UserPreference]:
    return USER_PREFERENCE_STORE.get_relevant(user_id, task_context)
