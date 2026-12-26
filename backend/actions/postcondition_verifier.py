from typing import Any, Dict, List, Optional
from artemis.core.logger import get_logger

logger = get_logger("postcondition_verifier")

class PostconditionStatus:
    SUCCESS = "SUCCESS"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"

class PostconditionVerifier:
    """
    Verifies that expected UI state transitions occurred following an action.
    Strictly adheres to the 100% honest verification discipline:
    - SUCCESS: Explicit positive evidence detected on screen.
    - BLOCKED: HITL barrier detected (sign-in, shipping address, payment confirmation, OTP).
    - FAILED: Explicit rejection/error detected on screen.
    - UNKNOWN: Action was dispatched, but positive evidence was not observed. Never claims success.
    """

    @classmethod
    def verify_action(
        cls,
        action: str,
        screen_elements: List[Dict[str, Any]],
        expected_context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Validates postcondition based on screen elements.
        Returns:
            {
                "status": "SUCCESS" | "BLOCKED" | "FAILED" | "UNKNOWN",
                "verified": bool,
                "barrier": Optional[str],
                "details": str
            }
        """
        if expected_context is None:
            expected_context = {}

        action_norm = (action or "").lower().replace("-", "_").strip()
        elem_texts = " ".join([
            (e.get("text") or e.get("content-desc") or "").lower()
            for e in screen_elements
        ])
        resource_ids = " ".join([
            (e.get("resource-id") or "").lower()
            for e in screen_elements
        ])

        # -----------------------------------------------------------------
        # 1. ADD TO CART
        # -----------------------------------------------------------------
        if action_norm in {"add_to_cart", "cart"}:
            # Generic cart labels and counts are not evidence that the target
            # listing, variant and quantity were added by this command.

            # Check for HITL Barriers
            if any(k in elem_texts for k in ["sign in", "welcome back", "email or username", "password"]):
                return {
                    "status": PostconditionStatus.BLOCKED,
                    "verified": False,
                    "barrier": "sign_in",
                    "details": "eBay sign-in authentication barrier detected on device"
                }
            if any(k in elem_texts for k in ["almost there", "shipping address", "delivery address", "add address", "street address", "postal code", "zip code"]):
                return {
                    "status": PostconditionStatus.BLOCKED,
                    "verified": False,
                    "barrier": "shipping_address",
                    "details": "Shipping address required before adding to cart"
                }
            if any(k in elem_texts for k in ["please select an option", "please select a size", "please select a color", "select options"]):
                return {
                    "status": PostconditionStatus.BLOCKED,
                    "verified": False,
                    "barrier": "variant_required",
                    "details": "Unselected required variant barrier detected on screen"
                }

            # Check for Failures
            if any(k in elem_texts for k in ["out of stock", "listing has ended", "seller does not ship"]):
                return {
                    "status": PostconditionStatus.FAILED,
                    "verified": False,
                    "barrier": None,
                    "details": "Listing is out of stock or cannot be added to cart"
                }

            # Check for Positive Evidence
            cart_success_terms = ["added to cart", "go to checkout", "view in cart", "item added to your cart", "added to your cart"]
            if any(term in elem_texts for term in cart_success_terms):
                return {
                    "status": PostconditionStatus.SUCCESS,
                    "verified": True,
                    "barrier": None,
                    "details": "Item successfully added to cart with UI confirmation"
                }

            return {
                "status": PostconditionStatus.UNKNOWN,
                "verified": False,
                "barrier": None,
                "details": "Add to Cart confirmation text not observed on screen"
            }

        # -----------------------------------------------------------------
        # 2. BUY NOW / CHECKOUT
        # -----------------------------------------------------------------
        if action_norm in {"buy_now", "buy_it_now", "buying_options", "checkout"}:
            # Safety Rule: Never provider-verify a financial purchase using visible text or screen XML.
            # Barrier detection for manual takeover:
            if any(term in elem_texts for term in ("sign in", "welcome back", "email or username", "password", "continue with google")):
                return {
                    "status": PostconditionStatus.BLOCKED,
                    "verified": False,
                    "barrier": "sign_in",
                    "details": "Buyer must sign in directly on eBay."
                }
            if any(term in elem_texts for term in ("almost there", "shipping address", "delivery address", "add address", "street address", "zip code")):
                return {
                    "status": PostconditionStatus.BLOCKED,
                    "verified": False,
                    "barrier": "shipping_address",
                    "details": "Buyer must complete shipping address directly on eBay."
                }
            if any(term in elem_texts for term in ("place order", "review order", "pay now", "pay with", "payment method", "buying options", "otp")):
                return {
                    "status": PostconditionStatus.BLOCKED,
                    "verified": False,
                    "barrier": "payment_barrier",
                    "details": "Buyer must finish this step directly on eBay."
                }
            if any(k in elem_texts for k in ["out of stock", "listing has ended", "this item cannot be purchased"]):
                return {
                    "status": PostconditionStatus.FAILED,
                    "verified": False,
                    "barrier": None,
                    "details": "Item is no longer available for Buy It Now"
                }

            return {
                "status": PostconditionStatus.UNKNOWN,
                "verified": False,
                "barrier": None,
                "details": "Checkout outcome not independently verified. Provider verification required."
            }

        # -----------------------------------------------------------------
        # 3. OPEN / SELECT ITEM
        # -----------------------------------------------------------------
        if action_norm in {"open_item", "select_item"}:
            expected_title = expected_context.get("title", "").lower()
            if expected_title:
                tokens = [t for t in expected_title.split()[:4] if len(t) > 3 and t not in {"with", "brand", "item", "product", "ebay"}]
                if tokens and any(t in elem_texts for t in tokens):
                    return {
                        "status": PostconditionStatus.SUCCESS,
                        "verified": True,
                        "barrier": None,
                        "details": "Target product page verified open"
                    }
            # Fallback check for item detail UI controls
            if any(k in elem_texts for k in ["add to cart", "buy it now", "about this item"]):
                return {
                    "status": PostconditionStatus.SUCCESS,
                    "verified": True,
                    "barrier": None,
                    "details": "Product listing controls verified open"
                }

            return {
                "status": PostconditionStatus.UNKNOWN,
                "verified": False,
                "barrier": None,
                "details": "Target item title keywords not observed on screen"
            }

        # -----------------------------------------------------------------
        # 4. SET QUANTITY
        # -----------------------------------------------------------------
        if action_norm in {"set_quantity", "quantity"}:
            expected_qty = str(expected_context.get("quantity") or expected_context.get("qty") or "1")
            if any(k in elem_texts for k in [f"qty: {expected_qty}", f"quantity: {expected_qty}", f"qty {expected_qty}", f"quantity {expected_qty}"]):
                return {
                    "status": PostconditionStatus.SUCCESS,
                    "verified": True,
                    "barrier": None,
                    "details": f"Quantity {expected_qty} verified on screen"
                }
            return {
                "status": PostconditionStatus.UNKNOWN,
                "verified": False,
                "barrier": None,
                "details": f"Quantity {expected_qty} could not be positively verified on screen"
            }

        # -----------------------------------------------------------------
        # 5. SELECT VARIANT
        # -----------------------------------------------------------------
        if action_norm in {"select_variant", "variant"}:
            v_val = str(expected_context.get("value") or "").lower()
            if v_val and v_val in elem_texts:
                return {
                    "status": PostconditionStatus.SUCCESS,
                    "verified": True,
                    "barrier": None,
                    "details": f"Variant value '{v_val}' verified on screen"
                }
            return {
                "status": PostconditionStatus.UNKNOWN,
                "verified": False,
                "barrier": None,
                "details": f"Variant value '{v_val}' could not be positively verified on screen"
            }

        # -----------------------------------------------------------------
        # 6. ADD TO WATCHLIST
        # -----------------------------------------------------------------
        if action_norm in {"add_to_watchlist", "watchlist"}:
            # Positive confirmation
            pos_terms = ["watching", "added to watchlist", "in your watchlist", "remove from watchlist"]
            if any(term in elem_texts for term in pos_terms):
                return {
                    "status": PostconditionStatus.SUCCESS,
                    "verified": True,
                    "barrier": None,
                    "details": "Item successfully verified in user watchlist"
                }
            # Check for sign-in barrier
            if any(k in elem_texts for k in ["sign in", "welcome back", "email or username"]):
                return {
                    "status": PostconditionStatus.BLOCKED,
                    "verified": False,
                    "barrier": "sign_in",
                    "details": "Sign-in required to add item to watchlist"
                }
            return {
                "status": PostconditionStatus.UNKNOWN,
                "verified": False,
                "barrier": None,
                "details": "Watchlist confirmation state not observed on screen"
            }

        return {
            "status": PostconditionStatus.UNKNOWN,
            "verified": False,
            "barrier": None,
            "details": f"Unknown or unverified postcondition for action: {action}"
        }
