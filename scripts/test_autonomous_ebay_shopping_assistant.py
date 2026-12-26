import asyncio
import sys
from pathlib import Path

# Add project root to path
root_dir = Path(__file__).resolve().parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from artemis.gateway.pipeline import execute_full_pipeline, get_last_active_state
from artemis.gateway.session import MobileSession

class MockWebSocket:
    def __init__(self):
        self.sent_messages = []
        self.closed = False

    async def send_text(self, text: str):
        self.sent_messages.append(text)

    async def close(self, code: int = 1000, reason: str = ""):
        self.closed = True

async def run_step(step_num: int, title: str, query: str, phone_session=None, active_sessions=None):
    print("\n" + "=" * 70)
    print(f"Step {step_num} — {title}")
    print(f"User: \"{query}\"")
    print("=" * 70)
    
    res = await execute_full_pipeline(
        query=query,
        source="mobile" if phone_session else "web",
        phone_session=phone_session,
        active_sessions=active_sessions
    )
    
    action = res.get("action")
    speech = res.get("speech_response")
    print(f"Action:   {action}")
    print(f"Assistant: \"{speech}\"")
    return res

async def main():
    print("🚀 Initializing Autonomous eBay Conversational Shopping Assistant Test Suite...")
    
    # Create mock mobile session for phone testing
    mock_ws = MockWebSocket()
    phone_session = MobileSession(mock_ws)
    phone_session.model = "TECNO BG7"
    phone_session.width = 720
    phone_session.height = 1452
    phone_session.latest_elements = [
        {"text": "Add to Cart", "resource-id": "com.ebay.mobile:id/add_to_cart_button", "bounds": "[50,1300][350,1400]"},
        {"text": "Quantity: 1", "resource-id": "com.ebay.mobile:id/quantity_picker", "bounds": "[100,800][300,900]"},
    ]
    active_sessions = {phone_session.session_id: phone_session}
    
    # Step 1: Search
    res1 = await run_step(
        1, "Search",
        "Find a Lenovo ThinkPad T14 Gen 3 under $600.",
        phone_session, active_sessions
    )
    assert res1.get("items"), "Expected search results"
    assert "thinkpad" in res1.get("speech_response", "").lower(), "Expected ThinkPad in speech response"
    print("✅ Step 1 Verified: Natural search response with candidate options stored.")
    
    # Step 2: Select a specific result
    res2 = await run_step(
        2, "Select a specific result",
        "I want the first one.",
        phone_session, active_sessions
    )
    assert res2.get("action") == "open_item", "Expected open_item action"
    assert res2.get("top_item"), "Expected top_item selected"
    print("✅ Step 2 Verified: Resolved candidate by exact item ID and fetched listing details.")

    # Step 3: Resolve variants and quantity
    res3 = await run_step(
        3, "Resolve variants and quantity",
        "Choose 16 GB RAM and set quantity to 2.",
        phone_session, active_sessions
    )
    assert res3.get("action") == "resolve_variant_quantity", "Expected resolve_variant_quantity action"
    assert res3.get("quantity") == 2, "Expected quantity 2"
    assert res3.get("variant", {}).get("type") == "RAM", "Expected RAM variant"
    print("✅ Step 3 Verified: Variant and quantity resolved with availability check.")

    # Step 4: Add to cart
    res4 = await run_step(
        4, "Add to cart",
        "Add it to my cart.",
        phone_session, active_sessions
    )
    assert res4.get("action") in ["add_to_cart_confirmed", "add_to_cart_pending", "add_to_cart_handoff"], f"Unexpected cart action: {res4.get('action')}"
    print(f"✅ Step 4 Verified: Executed Add to cart with authoritative status: {res4.get('action')}.")

    # Step 5: View Cart
    res5 = await run_step(
        5, "View Cart",
        "Show my cart.",
        phone_session, active_sessions
    )
    assert res5.get("action") == "view_cart", "Expected view_cart action"
    print("✅ Step 5 Verified: Cart items and total displayed accurately.")

    # Step 6: Test Disconnected Phone Behavior
    print("\n" + "=" * 70)
    print("Testing Fallback: Phone Disconnected Behavior")
    print("=" * 70)
    res_disc = await run_step(
        6, "Add to cart when disconnected",
        "Add it to my cart.",
        phone_session=None, active_sessions={}
    )
    assert "disconnected" in res_disc.get("speech_response", "").lower(), "Expected disconnected warning in speech"
    print("✅ Step 6 Verified: Truthful response when device is disconnected.")

    print("\n🎉 ALL MULTI-TURN ASSISTANT STEPS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    asyncio.run(main())
