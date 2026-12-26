import asyncio
import os
import sys
from pathlib import Path

root_dir = Path(__file__).resolve().parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from dotenv import load_dotenv
load_dotenv(root_dir / ".env", override=False)

from artemis.ai.conversational_advisor import ConversationalAdvisor


async def test_speech_generation():
    print("================================================================================")
    print("CONVERSATIONAL ADVISOR VOICE RESPONSE SYNTHESIS TEST")
    print("================================================================================\n")

    top_item = {
        "title": "Samsung Galaxy S21 5G 128GB Phantom Gray Unlocked",
        "base_price": 249.99,
        "condition": "Very Good - Refurbished",
        "seller": {"feedbackPercentage": 99.2}
    }
    runner_item = {
        "title": "Samsung Galaxy S21+ 5G 128GB Black Unlocked",
        "base_price": 289.00,
        "condition": "Excellent - Refurbished",
    }

    test_cases = [
        ("Turn 1 (Purpose Discovery)", "I want to buy a Samsung Phone", "Samsung Phone", {}, False),
        ("Turn 2 (Quality Discovery)", "For photography and travel", "Samsung Phone", {"use_case": "photography and travel"}, False),
        ("Turn 4 (Product Comparison)", "Which one is best between these two?", "Samsung Phone", {"use_case": "photography and travel"}, True),
        ("Turn 5 (Product Selection)", "I want the first Galaxy S21 option", "Samsung Phone", {"use_case": "photography"}, True),
        ("Turn 6 (Add to Cart)", "Add it to my cart please", "Samsung Phone", {}, True),
        ("Turn 7 (Buy Now / Checkout)", "I want to buy it now", "Samsung Phone", {}, True),
        ("Turn 8 (Checkout Credentials)", "I'm checking out now", "Samsung Phone", {"missing_credentials": ["shipping_address", "payment_method"]}, True),
        ("Turn 9 (Order Confirmed)", "I have completed checkout, please place my order", "Samsung Phone", {}, True),
    ]

    for label, query, product_q, constraints, rec_allowed in test_cases:
        speech = await ConversationalAdvisor._llm_synthesize_recommendation_async(
            raw_query=query,
            clean_product_query=product_q,
            top_item=top_item,
            runner_item=runner_item,
            constraints=constraints,
            unexplored_aspects=[],
            draft_speech="",
            rec_allowed=rec_allowed
        )
        print(f"[{label}]")
        print(f"Query : \"{query}\"")
        print(f"Speech: \"{speech}\"")
        print("-" * 80)

if __name__ == "__main__":
    asyncio.run(test_speech_generation())
