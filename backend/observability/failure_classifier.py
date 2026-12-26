from enum import Enum
from typing import Any, Dict, Optional

class FailureCategory(str, Enum):
    UNSUPPORTED_ASPECT = "UNSUPPORTED_ASPECT"
    CATEGORY_RESOLUTION_FAILED = "CATEGORY_RESOLUTION_FAILED"
    PRICE_OUT_OF_BOUNDS = "PRICE_OUT_OF_BOUNDS"
    EMPTY_SEARCH_RESULTS = "EMPTY_SEARCH_RESULTS"
    API_AUTH_EXPIRED = "API_AUTH_EXPIRED"
    DEVICE_DISCONNECTED = "DEVICE_DISCONNECTED"
    UI_ELEMENT_NOT_FOUND = "UI_ELEMENT_NOT_FOUND"
    POSTCONDITION_FAILED = "POSTCONDITION_FAILED"
    UNKNOWN = "UNKNOWN"

class FailureClassifier:
    """Classifies operational and search failures into actionable categories."""

    @classmethod
    def classify(cls, error_msg: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        msg_lower = error_msg.lower()

        if "aspect" in msg_lower and ("not supported" in msg_lower or "unknown" in msg_lower):
            return {
                "category": FailureCategory.UNSUPPORTED_ASPECT.value,
                "reason": "Requested aspect filter is not valid for this category",
                "remedy": "Drop unsupported aspect or handle via local text inspection"
            }

        if "price" in msg_lower and ("exceed" in msg_lower or "floor" in msg_lower or "budget" in msg_lower):
            return {
                "category": FailureCategory.PRICE_OUT_OF_BOUNDS.value,
                "reason": "Available listings do not meet the requested price constraints",
                "remedy": "Ask user if they would like to relax budget constraints"
            }

        if "401" in msg_lower or "token" in msg_lower or "auth" in msg_lower:
            return {
                "category": FailureCategory.API_AUTH_EXPIRED.value,
                "reason": "eBay OAuth token is missing or expired",
                "remedy": "Refresh application token via ebay_auth.get_application_token"
            }

        if "device" in msg_lower or "socket" in msg_lower or "session" in msg_lower:
            return {
                "category": FailureCategory.DEVICE_DISCONNECTED.value,
                "reason": "Android floating orb device session is inactive",
                "remedy": "Verify phone connection in Mission Control dashboard"
            }

        if "element" in msg_lower or "tap" in msg_lower or "button" in msg_lower:
            return {
                "category": FailureCategory.UI_ELEMENT_NOT_FOUND.value,
                "reason": "Target UI node could not be located on active screen",
                "remedy": "Scroll view or trigger screen re-perception"
            }

        return {
            "category": FailureCategory.UNKNOWN.value,
            "reason": error_msg,
            "remedy": "Check system logs for stack trace"
        }
