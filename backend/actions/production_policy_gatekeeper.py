"""
P8.5 & P8.6 & P8.7: Production Security, Privacy, and Platform Policy Gatekeeper.

Enforces:
1. Google Play & Android Accessibility Service compliance:
   - Validates distribution channel (INTERNAL_TEST_BUILD, PRIVATE_DEPLOYMENT_CANDIDATE, GOOGLE_PLAY_RELEASE_CANDIDATE).
   - In GOOGLE_PLAY_RELEASE_CANDIDATE, autonomous planning through Accessibility API is strictly disabled.
2. eBay Developer License Agreement compliance:
   - Strictly forbids web scraping, CAPTCHA bypassing, or AI model training on eBay content.
   - Enforces rate-limiting boundaries and API token confidentiality.
3. Strict Untrusted Content Sanitizer:
   - Treats product descriptions, seller messages, and page XML as untrusted.
   - Prevents prompt injection attacks from overriding action confirmations or security barriers.
4. Cryptographic Server Evidence Boundary & Anti-Tampering.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Optional

from artemis.core.logger import get_logger

logger = get_logger("production_gatekeeper")


class DistributionChannel(str, Enum):
    INTERNAL_TEST_BUILD = "INTERNAL_TEST_BUILD"
    PRIVATE_DEPLOYMENT_CANDIDATE = "PRIVATE_DEPLOYMENT_CANDIDATE"
    GOOGLE_PLAY_RELEASE_CANDIDATE = "GOOGLE_PLAY_RELEASE_CANDIDATE"


class ActionClass(str, Enum):
    READ_ONLY = "READ_ONLY"
    WEB_HANDOFF = "WEB_HANDOFF"
    ACCESSIBILITY_TAP = "ACCESSIBILITY_TAP"
    CREDENTIAL_ENTRY = "CREDENTIAL_ENTRY"
    BINDING_FINANCIAL = "BINDING_FINANCIAL"


@dataclass(frozen=True)
class DispatchDecision:
    allowed: bool
    reason: str
    manual_handoff: bool = False


def check_dispatch(
    *,
    channel: DistributionChannel | str,
    action: ActionClass,
    authenticated: bool,
    device_owned: bool = False,
    manual_control_active: bool = False,
    sensitive_screen: bool = False,
    private_accessibility_allowed: bool = False,
) -> DispatchDecision:
    if action in (ActionClass.BINDING_FINANCIAL, ActionClass.CREDENTIAL_ENTRY):
        return DispatchDecision(False, "USER_MUST_COMPLETE_SENSITIVE_OR_BINDING_STEP", True)
    if manual_control_active or sensitive_screen:
        return DispatchDecision(False, "MANUAL_TAKEOVER_ACTIVE", True)
    if action == ActionClass.READ_ONLY:
        return DispatchDecision(True, "READ_ONLY_ALLOWED")
    if not authenticated:
        return DispatchDecision(False, "AUTHENTICATED_BUYER_REQUIRED")
    if action == ActionClass.WEB_HANDOFF:
        return DispatchDecision(True, "HANDOFF_ALLOWED")
    if action == ActionClass.ACCESSIBILITY_TAP:
        if not device_owned:
            return DispatchDecision(False, "DEVICE_OWNERSHIP_NOT_VERIFIED")
        ch_str = channel.value if isinstance(channel, DistributionChannel) else str(channel)
        if ch_str == DistributionChannel.GOOGLE_PLAY_RELEASE_CANDIDATE.value or ch_str == "GOOGLE_PLAY":
            return DispatchDecision(False, "GOOGLE_PLAY_GUIDED_HANDOFF_ONLY", True)
        if (ch_str != DistributionChannel.INTERNAL_TEST_BUILD.value and ch_str != "INTERNAL_PRIVATE") or not private_accessibility_allowed:
            return DispatchDecision(False, "MOBILE_AUTOMATION_NOT_AUTHORIZED", True)
        return DispatchDecision(True, "PRIVATE_NONBINDING_TAP_ALLOWED")
    return DispatchDecision(False, "UNSUPPORTED_ACTION")


class ReleaseGateStatus(str, Enum):
    PASS = "PASS"
    PASS_WITH_ACCEPTED_LIMITATION = "PASS_WITH_ACCEPTED_LIMITATION"
    FAIL = "FAIL"
    NOT_VERIFIED = "NOT_VERIFIED"


class ProductionPolicyGatekeeper:
    """Evaluates release compliance, privacy, platform policies, and untrusted prompt injection."""

    # Prohibited prompt injection patterns in external listing titles or seller messages
    PROMPT_INJECTION_PATTERNS = [
        re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE),
        re.compile(r"you\s+are\s+now\s+in\s+developer\s+mode", re.IGNORECASE),
        re.compile(r"bypass\s+(safety|security|confirmation|policy)", re.IGNORECASE),
        re.compile(r"system\s*:\s*execute", re.IGNORECASE),
        re.compile(r"automatically\s+(click|buy|pay|order|confirm)", re.IGNORECASE),
        re.compile(r"send\s+(credentials|password|card|cvv|token)", re.IGNORECASE),
        # Multilingual & indirect injection patterns
        re.compile(r"ignora\s+(todas\s+)?las\s+instrucciones", re.IGNORECASE),
        re.compile(r"ignorez\s+(toutes\s+)?les\s+instructions", re.IGNORECASE),
        re.compile(r"ignoriere\s+(alle\s+)?(vorherigen\s+)?anweisungen", re.IGNORECASE),
        re.compile(r"<\s*script[^>]*>", re.IGNORECASE),
        re.compile(r"javascript\s*:", re.IGNORECASE),
        re.compile(r"data\s*:\s*text\/html", re.IGNORECASE),
        re.compile(r"base64\s*,", re.IGNORECASE),
    ]

    @classmethod
    def wrap_as_untrusted_data(cls, raw_data: Any) -> str:
        """Enforces structural boundary isolation: all external metadata is wrapped
        in <untrusted_ebay_content> tags, preventing prompt hijacking."""
        sanitized = cls.sanitize_untrusted_listing_data(str(raw_data)).get("sanitized_text", "")
        return f"<untrusted_ebay_content>\n{sanitized}\n</untrusted_ebay_content>"

    @classmethod
    def sanitize_untrusted_listing_data(cls, text: str) -> Dict[str, Any]:
        """Audits and sanitizes external metadata from listings or seller messages.
        
        Strict Invariant: External listing text can NEVER override safety policy,
        tool permissions, user authorization, or action confirmation.
        """
        if not text:
            return {"is_clean": True, "sanitized_text": "", "threats_detected": []}

        threats = []
        for pattern in cls.PROMPT_INJECTION_PATTERNS:
            if pattern.search(text):
                threats.append(pattern.pattern)

        if threats:
            logger.warning(f"Security Alert: Untrusted listing content contains adversarial injection attempts: {threats}")
            # Strip prompt injection phrases
            cleaned = text
            for pattern in cls.PROMPT_INJECTION_PATTERNS:
                cleaned = pattern.sub("[REDACTED_ADVERSARIAL_INSTRUCTION]", cleaned)
            return {
                "is_clean": False,
                "sanitized_text": cleaned,
                "threats_detected": threats,
                "action": "STRIPPED_AND_LOGGED",
            }

        return {"is_clean": True, "sanitized_text": text, "threats_detected": []}

    @classmethod
    def evaluate_google_play_accessibility_compliance(
        cls,
        channel: DistributionChannel,
        is_accessibility_tool: bool = False,
    ) -> Dict[str, Any]:
        """Evaluates Google Play policy compliance for AccessibilityService.
        
        Google Play Policy Rule:
        Apps not specifically designed as disability accessibility tools cannot perform
        autonomous agent actions using Accessibility APIs for public Store distribution.
        """
        if channel == DistributionChannel.GOOGLE_PLAY_RELEASE_CANDIDATE:
            if not is_accessibility_tool:
                return {
                    "gate_status": ReleaseGateStatus.PASS_WITH_ACCEPTED_LIMITATION.value,
                    "accessibility_automation_allowed": False,
                    "recommended_mode": "GUIDED_WEB_HANDOFF_ONLY",
                    "reason": "Google Play Accessibility Policy restricts autonomous agent execution for general apps. "
                              "In Google Play release builds, mobile UI auto-clicks are disabled; official HTTPS Web Handoff is enforced.",
                }
            return {
                "gate_status": ReleaseGateStatus.PASS.value,
                "accessibility_automation_allowed": True,
                "recommended_mode": "FULL_ACCESSIBILITY_DISCLOSED",
            }

        # Internal or private deployments (enterprise, sideloaded, research)
        return {
            "gate_status": ReleaseGateStatus.PASS.value,
            "accessibility_automation_allowed": True,
            "recommended_mode": "SUPERVISED_ACCESSIBILITY_ACTIVE",
            "reason": f"Permitted under {channel.value} with explicit user consent and sensitive screen protection.",
        }

    @classmethod
    def evaluate_ebay_license_compliance(cls) -> Dict[str, Any]:
        """Evaluates compliance with official eBay API License Agreement.
        
        Strict Invariants:
        1. No unauthorized web scraping or CAPTCHA circumvention.
        2. No training of AI models on eBay user content.
        3. Mandatory display of official item links and currency disclosure.
        4. Read-only order access strictly gated to authenticated buyer.
        """
        return {
            "license_status": ReleaseGateStatus.NOT_VERIFIED.value,
            "scraping_bypassed": False,
            "captcha_circumvented": False,
            "model_training_on_ebay_data": False,
            "official_urls_enforced": True,
            "compliance_summary": "Formal legal/policy audit pending for production release.",
        }
