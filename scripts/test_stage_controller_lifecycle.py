import asyncio
import os
import sys
from pathlib import Path

# Set up project root in python search path
root_dir = Path(__file__).resolve().parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from dotenv import load_dotenv
load_dotenv(root_dir / ".env", override=False)

from backend.conversation.stage_controller import ConversationStageController, ConversationStage


async def test_stages():
    turns = [
        ("Turn 1: Broad Query", "I want to buy a Samsung Phone", {}, False),
        ("Turn 2: Purpose Stated", "Mainly for photography and videos", {"use_case": "photography and videos"}, False),
        ("Turn 3: Specific Constraints", "Galaxy S21 256GB under $300", {"model": "Galaxy S21", "storage": "256GB", "price_max": 300}, False),
        ("Turn 4: Comparison Request", "Which one is best between these options?", {"model": "Galaxy S21"}, True),
        ("Turn 5: Selection", "I want the first one", {"selected_item": True}, True),
        ("Turn 6: Add to Cart", "Add to cart please", {}, True),
        ("Turn 7: Buy Now", "Proceed to checkout now", {}, True),
        ("Turn 8: Credentials/Address", "I filled in my shipping address", {"missing_credentials": ["payment_method"]}, True),
        ("Turn 9: Confirm Order", "Please confirm order and place it", {}, True),
    ]

    print("================================================================================")
    print("STAGE CONTROLLER LIFECYCLE VERIFICATION (100% DYNAMIC, ZERO HARDCODING)")
    print("================================================================================\n")

    for label, query, state, has_disp in turns:
        res = await ConversationStageController.evaluate_stage_async(
            raw_query=query,
            constraints=state,
            active_state=state,
            has_displayed_products=has_disp
        )
        print(f"[{label}]")
        print(f"Customer Input    : \"{query}\"")
        print(f"Evaluated Stage   : {res.get('current_stage')}")
        print(f"Next Action       : {res.get('next_action')}")
        print(f"Search Ready      : {res.get('search_ready')}")
        print(f"Comparison Allowed: {res.get('comparison_allowed')}")
        print(f"Reason            : {res.get('reason')}")
        print(f"Response Guidance : {res.get('response_guidance')}")
        print("-" * 80)

if __name__ == "__main__":
    asyncio.run(test_stages())
