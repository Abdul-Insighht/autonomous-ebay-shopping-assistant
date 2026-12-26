import asyncio
import sys
from pathlib import Path

# Add project root to path
root_dir = Path(__file__).resolve().parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from artemis.core.config import settings
from artemis.ai.constraint_parser import constraint_parser
from artemis.ebay.client import ebay_client
from artemis.ai.speech_generator import speech_generator

async def test_query(prompt: str):
    print("\n" + "=" * 60)
    print(f"🛒 Testing Prompt: \"{prompt}\"")
    print("=" * 60)
    
    # Stage 2: Parsing
    print("[1/4] Parsing constraints...")
    constraints = await constraint_parser.parse(prompt)
    print(f"      Parsed Query: {constraints.get('search_query')}")
    print(f"      Max Price:    ${constraints.get('price_max')}")
    print(f"      Aspects:      {constraints.get('aspect_filters')}")
    print(f"      Conditions:   {constraints.get('conditions')}")
    
    # Stages 3, 4, 5: Searching & Validating
    print("\n[2/4] Executing eBay Browse API & Verification...")
    res = await ebay_client.search(constraints)
    print(f"      Total Latency:    {res.get('latency_ms')} ms")
    print(f"      Live eBay API:    {res.get('is_live_api')}")
    print(f"      Raw Candidates:   {res.get('raw_count')}")
    print(f"      Verified Passed:  {res.get('verified_count')}")
    
    # Stage 6: Voice Speech Output
    print("\n[3/4] Formulating Friendly Voice Output for Android TTS...")
    speech = await speech_generator.generate_response_async(res, constraints)
    print(f"      Spoken Response: \"{speech}\"")
    
    # Top Item Showcase
    items = res.get("items", [])
    if items:
        top = items[0]
        print("\n[4/4] Top Verified Recommendation:")
        print(f"      Title:  {top.get('title')}")
        print(f"      Price:  ${top.get('price', {}).get('value')} {top.get('price', {}).get('currency')}")
        print(f"      Seller: {top.get('seller', {}).get('username')} ({top.get('seller', {}).get('feedbackPercentage')}%)")
        print(f"      URL:    {top.get('itemWebUrl')}")
        print(f"      Score:  {top.get('composite_score')} / 100")
    else:
        print("\n[4/4] No items passed validation.")

async def main():
    test_queries = [
        "ThinkPad T14 Gen 3 under $600 with 16GB RAM and 512GB SSD in refurbished condition",
        "iPhone 13 Pro under $550 in excellent condition",
    ]
    for q in test_queries:
        await test_query(q)

if __name__ == "__main__":
    asyncio.run(main())
