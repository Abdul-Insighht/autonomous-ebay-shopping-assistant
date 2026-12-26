"""
Deterministic Compatibility Resolver and Policy Engine for Conversational AI Shopping.

Separates interface presentation, API documentation, and verified test outcomes.
Implements fail-closed policy enforcement, category inheritance, and structured query generation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.filters.registry_store import RegistryStore

logger = logging.getLogger(__name__)


class EnforcementAction(str, Enum):
    """Authoritative policy decision for constraint enforcement."""
    DIRECT_API = "direct_api"
    DERIVED_API = "derived_api"
    POST_FILTER = "post_filter"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


@dataclass
class ConstraintResolution:
    """Detailed resolution result for a single search constraint."""
    filter_id: str
    canonical_name: str
    channel_id: str
    action: EnforcementAction
    support_status: str
    support_mode: str
    verification_status: str
    can_safely_claim: bool
    api_parameter: Optional[str] = None
    parameter_value: Optional[str] = None
    post_filter_predicate: Optional[str] = None
    conditions: List[str] = field(default_factory=list)
    limitations: List[str] = field(default_factory=list)
    reason: str = ""


@dataclass
class ResolutionPlan:
    """Complete execution plan emitted by the Policy Engine for a multi-constraint request."""
    marketplace_id: str
    category_id: Optional[str]
    target_channel: str
    resolutions: List[ConstraintResolution]
    browse_api_field_filters: List[str] = field(default_factory=list)
    browse_api_aspect_filters: List[str] = field(default_factory=list)
    post_filter_rules: List[Dict[str, Any]] = field(default_factory=list)
    unsupported_constraints: List[str] = field(default_factory=list)
    safe_claims: List[str] = field(default_factory=list)
    disclaimers: List[str] = field(default_factory=list)

    @property
    def compiled_filter_param(self) -> Optional[str]:
        """Return combined Browse API 'filter' parameter string."""
        if not self.browse_api_field_filters:
            return None
        return ",".join(self.browse_api_field_filters)

    @property
    def compiled_aspect_filter_param(self) -> Optional[str]:
        """Return combined Browse API 'aspect_filter' parameter string."""
        if not self.browse_api_aspect_filters:
            return None
        return ",".join(self.browse_api_aspect_filters)


class PolicyEngine:
    """
    Evaluates resolved capabilities to produce a deterministic enforcement action.
    Fails closed: unverified or unknown capabilities are never assumed to be supported.
    """

    @staticmethod
    def evaluate(capability: Dict[str, Any]) -> EnforcementAction:
        """
        Evaluate a capability record and return the strict EnforcementAction.
        """
        support_status = capability.get("support_status", "unknown")
        support_mode = capability.get("support_mode", "none")
        verification_status = capability.get("verification_status", "unverified")

        # 1. Check for explicit unsupported
        if support_status == "unsupported" or support_mode == "none":
            return EnforcementAction.UNSUPPORTED

        # 2. Check for unknown or unverified
        if support_status == "unknown" or verification_status in ("unverified", "failed", "stale"):
            # If native/derived but unverified, fail closed to UNKNOWN
            return EnforcementAction.UNKNOWN

        # 3. Verified supported capabilities
        if support_status in ("supported", "partial"):
            if support_mode == "native":
                return EnforcementAction.DIRECT_API
            elif support_mode == "derived":
                return EnforcementAction.DERIVED_API
            elif support_mode == "post_filter":
                return EnforcementAction.POST_FILTER

        return EnforcementAction.UNKNOWN


class CompatibilityResolver:
    """
    Main resolver queried by Conversational AI to determine filter compatibility,
    generate executable API queries, and construct truthful user-facing claims.
    """

    def __init__(self, store: Optional[RegistryStore] = None):
        self.store = store or RegistryStore()
        # Ensure default baseline matrix is present
        self.store.seed_default_matrix()

    def resolve_constraint(
        self,
        filter_id: str,
        marketplace_id: str = "EBAY_US",
        category_id: Optional[str] = None,
        channel_id: str = "browse_api",
        value: Any = None,
        operator: str = "equals",
        client_version: Optional[str] = None
    ) -> ConstraintResolution:
        """
        Resolve a single constraint against the registry store and evaluate its enforcement action.
        """
        # Look up capability in registry store
        cap = self.store.get_capability(
            filter_id=filter_id,
            channel_id=channel_id,
            marketplace_id=marketplace_id,
            category_id=category_id,
            allow_global_fallback=True
        )

        if not cap:
            return ConstraintResolution(
                filter_id=filter_id,
                canonical_name=filter_id.replace("_", " ").title(),
                channel_id=channel_id,
                action=EnforcementAction.UNKNOWN,
                support_status="unknown",
                support_mode="none",
                verification_status="unverified",
                can_safely_claim=False,
                reason="No capability record found in registry."
            )

        # Evaluate through Policy Engine
        action = PolicyEngine.evaluate(cap)
        mapping = cap.get("mapping", {})
        conditions = cap.get("conditions", [])
        limitations = cap.get("limitations", [])

        api_param = None
        param_value = None
        post_filter = None
        can_safely_claim = (action in (EnforcementAction.DIRECT_API, EnforcementAction.DERIVED_API, EnforcementAction.POST_FILTER))

        kind = mapping.get("kind", "none")

        if action == EnforcementAction.DIRECT_API:
            if kind == "browse_filter":
                api_param = "filter"
                op_pattern = mapping.get("operator", "")
                param_value = self._format_browse_filter(filter_id, op_pattern, value, marketplace_id=marketplace_id)
            elif kind == "aspect_filter":
                api_param = "aspect_filter"
                aspect_name = mapping.get("aspect_name", filter_id.replace("_", " ").title())
                param_value = f"{aspect_name}:{value}"

        elif action in (EnforcementAction.POST_FILTER, EnforcementAction.DERIVED_API):
            post_filter = filter_id

        reason = f"Enforced via {action.value} ({cap.get('support_mode')} mode, verification: {cap.get('verification_status')})"

        return ConstraintResolution(
            filter_id=filter_id,
            canonical_name=cap.get("canonical_name", filter_id.replace("_", " ").title()),
            channel_id=channel_id,
            action=action,
            support_status=cap.get("support_status", "unknown"),
            support_mode=cap.get("support_mode", "none"),
            verification_status=cap.get("verification_status", "unverified"),
            can_safely_claim=can_safely_claim,
            api_parameter=api_param,
            parameter_value=param_value,
            post_filter_predicate=post_filter,
            conditions=conditions,
            limitations=limitations,
            reason=reason
        )

    def resolve_user_constraints(
        self,
        constraints: List[Dict[str, Any]],
        marketplace_id: str = "EBAY_US",
        category_id: Optional[str] = None,
        target_channel: str = "browse_api",
        client_version: Optional[str] = None
    ) -> ResolutionPlan:
        """
        Resolve a structured list of conversational shopping constraints into an executable ResolutionPlan.
        """
        resolutions: List[ConstraintResolution] = []
        field_filters: List[str] = []
        aspect_filters: List[str] = []
        post_filter_rules: List[Dict[str, Any]] = []
        unsupported: List[str] = []
        safe_claims: List[str] = []
        disclaimers: List[str] = []

        for c in constraints:
            fid = c.get("filter_id")
            val = c.get("value")
            op = c.get("operator", "equals")

            res = self.resolve_constraint(
                filter_id=fid,
                marketplace_id=marketplace_id,
                category_id=category_id,
                channel_id=target_channel,
                value=val,
                operator=op,
                client_version=client_version
            )
            resolutions.append(res)

            if res.action == EnforcementAction.DIRECT_API:
                if res.api_parameter == "filter" and res.parameter_value:
                    field_filters.append(res.parameter_value)
                elif res.api_parameter == "aspect_filter" and res.parameter_value:
                    aspect_filters.append(res.parameter_value)
                safe_claims.append(f"Guaranteed by eBay search API: {res.canonical_name} = {val}")

            elif res.action == EnforcementAction.DERIVED_API:
                post_filter_rules.append({
                    "filter_id": fid,
                    "operator": op,
                    "target_value": val
                })
                safe_claims.append(f"Derived from eBay item details: {res.canonical_name} meets requirement")
                disclaimers.append(f"Field '{res.canonical_name}' evaluated from item payload; verified via derived inspection.")

            elif res.action == EnforcementAction.POST_FILTER:
                post_filter_rules.append({
                    "filter_id": fid,
                    "operator": op,
                    "target_value": val
                })
                safe_claims.append(f"Verified via item details: {res.canonical_name} meets requirement")
                disclaimers.append(f"Item specific '{res.canonical_name}' evaluated after retrieval; coverage depends on seller item specifics.")

            elif res.action in (EnforcementAction.UNSUPPORTED, EnforcementAction.UNKNOWN):
                unsupported.append(fid)
                disclaimers.append(f"Constraint '{res.canonical_name}' cannot be guaranteed natively by the API; manual inspection recommended.")

            for lim in res.limitations:
                if lim not in disclaimers:
                    disclaimers.append(lim)

        return ResolutionPlan(
            marketplace_id=marketplace_id,
            category_id=category_id,
            target_channel=target_channel,
            resolutions=resolutions,
            browse_api_field_filters=field_filters,
            browse_api_aspect_filters=aspect_filters,
            post_filter_rules=post_filter_rules,
            unsupported_constraints=unsupported,
            safe_claims=safe_claims,
            disclaimers=disclaimers
        )

    def answer_capability_question(
        self,
        filter_id: str,
        marketplace_id: str = "EBAY_US",
        category_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Answer the 6 architectural capability questions for any filter:
        1. Visible on Desktop Website, Android App, and iOS App?
        2. Can Browse API enforce it directly or post-filter?
        3. Does Taxonomy API expose relevant aspect name and permitted values?
        4. Has the filter been tested against real API responses?
        5. Is support marketplace-specific, app-version-specific, or category-dependent?
        6. Can the Conversational AI safely claim that a returned product meets the user constraint?
        """
        caps = self.store.get_all_channel_capabilities(
            filter_id=filter_id,
            marketplace_id=marketplace_id,
            category_id=category_id
        )

        web = caps.get("website") or {}
        droid = caps.get("android") or {}
        ios = caps.get("ios") or {}
        browse = caps.get("browse_api") or {}
        tax = caps.get("taxonomy_api") or {}

        # 1. UI Visibility
        ui_visible = {
            "desktop_website": web.get("support_status") == "supported",
            "android_app": droid.get("support_status") == "supported",
            "ios_app": ios.get("support_status") == "supported"
        }

        # 2. Browse API Enforcement
        browse_mode = browse.get("support_mode", "none")
        browse_status = browse.get("support_status", "unknown")
        browse_enforcement = {
            "can_enforce_directly": (browse_status == "supported" and browse_mode == "native"),
            "requires_post_filtering": (browse_mode == "post_filter"),
            "support_mode": browse_mode,
            "status": browse_status
        }

        # 3. Taxonomy API exposure
        tax_mapping = tax.get("mapping", {})
        taxonomy_exposure = {
            "exposed": tax.get("support_status") == "supported",
            "aspect_name": tax_mapping.get("aspect_name"),
            "permitted_values": tax_mapping.get("enum_values", [])
        }

        # 4. Real API Testing
        browse_ver = browse.get("verification_status", "unverified")
        tested = {
            "tested_and_verified": browse_ver == "passed",
            "verification_status": browse_ver,
            "verified_at": browse.get("verified_at")
        }

        # 5. Scope dependencies
        scope_dependencies = {
            "marketplace_specific": True,
            "category_dependent": (browse.get("category_id") is not None),
            "app_version_specific": (droid.get("client_version") is not None or ios.get("client_version") is not None)
        }

        # 6. Safe AI Claim
        can_safely_claim = (browse_status == "supported" and browse_ver == "passed")

        return {
            "filter_id": filter_id,
            "marketplace_id": marketplace_id,
            "category_id": category_id,
            "ui_visibility": ui_visible,
            "browse_api_enforcement": browse_enforcement,
            "taxonomy_exposure": taxonomy_exposure,
            "testing_and_verification": tested,
            "scope_dependencies": scope_dependencies,
            "can_safely_claim": can_safely_claim
        }

    @staticmethod
    def _marketplace_currency(marketplace_id: str = "EBAY_US") -> str:
        m_map = {
            "EBAY_US": "USD", "EBAY_GB": "GBP", "EBAY_DE": "EUR", "EBAY_AU": "AUD",
            "EBAY_CA": "CAD", "EBAY_FR": "EUR", "EBAY_IT": "EUR", "EBAY_ES": "EUR",
            "EBAY_JP": "JPY", "EBAY_IN": "INR", "EBAY_NL": "EUR", "EBAY_BE": "EUR",
            "EBAY_AT": "EUR", "EBAY_CH": "CHF", "EBAY_IE": "EUR", "EBAY_PL": "PLN",
            "EBAY_SG": "SGD", "EBAY_MY": "MYR", "EBAY_PH": "PHP", "EBAY_HK": "HKD"
        }
        return m_map.get(str(marketplace_id).upper(), "USD")

    def _format_browse_filter(self, filter_id: str, pattern: str, value: Any, marketplace_id: str = "EBAY_US") -> str:
        """Format field filter string using pattern."""
        if filter_id == "price":
            curr = self._marketplace_currency(marketplace_id)
            if isinstance(value, dict):
                p_min = value.get("min", "")
                p_max = value.get("max", "")
                curr = value.get("currency") or value.get("priceCurrency") or curr
                return f"price:[{p_min}..{p_max}],priceCurrency:{curr}"
            elif isinstance(value, (int, float)):
                return f"price:[..{value}],priceCurrency:{curr}"
            return f"price:[..{value}],priceCurrency:{curr}"
        elif filter_id == "condition":
            cond_map = {
                "new": "1000",
                "open box": "1500",
                "certified refurbished": "2000",
                "used": "3000",
                "pre-owned": "3000"
            }
            code = cond_map.get(str(value).lower(), str(value))
            return f"conditions:{{{code}}}"
        elif filter_id == "buying_option":
            return f"buyingOptions:{{{value}}}"
        elif filter_id == "free_shipping":
            return "maxDeliveryCost:0"
        elif filter_id == "returns_accepted":
            return "returnsAccepted:true"
        elif filter_id == "sellers":
            return f"sellers:{{{value}}}"
        return pattern or f"{filter_id}:{value}"
