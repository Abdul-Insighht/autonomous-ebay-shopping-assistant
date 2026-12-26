"""Shared runtime environment policy for ARTEMIS.

Single source of truth for production-mode detection across database guards,
authentication endpoints (/api/auth/dev-login), and signing-key enforcement.
"""

from __future__ import annotations

import os

_PRODUCTION_VALUES = frozenset({"prod", "production"})


def is_production_env() -> bool:
    """Return True if ANY of APP_ENV, ENVIRONMENT, or ARTEMIS_ENV indicates production."""
    for var in ("APP_ENV", "ENVIRONMENT", "ARTEMIS_ENV"):
        val = str(os.getenv(var) or "").strip().lower()
        if val in _PRODUCTION_VALUES:
            return True
    return False
