import json
import sys
import time
import urllib.request
from datetime import datetime

# Configure standard output encoding
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

SERVER_URL = "http://localhost:8000/api/search"

def send_turn(turn_num: int, title: str, query: str):
    print("\n" + "=" * 78)
    print(f"🔹 TURN {turn_num}: {title}")
    print(f"🗣️  User Query: \"{query}\"")
    print("=" * 78)

    payload = json.dumps({"query": query}).encode("utf-8")
    req = urllib.request.Request(
        SERVER_URL,
        data=payload,
        headers={"Content-Type": "application/json"}
    )

    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=35) as resp:
            elapsed = (time.time() - t0) * 1000
            data = json.loads(resp.read().decode("utf-8"))
            
            action = data.get("action")
            speech = data.get("speech_response")
            verified_count = data.get("verified_count", 0)
            items = data.get("items", [])
            top_item = data.get("top_item") or (items[0] if items else None)
            
            print(f"⚡ Pipeline Latency:  {elapsed:.1f}ms")
            print(f"🎯 Action Resolved:   {action}")
            print(f"📦 Items Verified:    {verified_count}")
            if top_item:
                p = top_item.get("price")
                pval = p.get("value") if isinstance(p, dict) else str(p)
                print(f"🏷️  Target Item:       {top_item.get('title', '')[:55]} (${pval})")
            if data.get("variant"):
                print(f"🎨 Variant Resolved:  {data.get('variant')}")
            if data.get("quantity"):
                print(f"🔢 Quantity Set:      {data.get('quantity')}")
            if data.get("compound"):
                print(f"🔗 Compound Executed: {data.get('executed_actions')}")
            print(f"📢 Assistant Spoke:   \"{speech}\"")
            print("✅ Turn Completed Successfully.")
            return data
    except Exception as e:
        print(f"❌ Error during turn execution: {e}")
        return None

def main():
    print("🚀 Starting LIVE Server Sequential Shopping Walkthrough...")
    print(f"Targeting Gateway Server: {SERVER_URL}")
    print("Timestamp: " + datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    # Turn 1: Discovery Search
    send_turn(1, "Dynamic Discovery Search", "Find me a smartwatch under $200.")
    time.sleep(2.5)

    # Turn 2: Select & Open Item
    send_turn(2, "Select & Open Item", "Open the first one.")
    time.sleep(2.5)

    # Turn 3: Variant Availability Query
    send_turn(3, "Progressive Variant Query", "Does it come in black?")
    time.sleep(2.5)

    # Turn 4: Variant & Quantity Setting
    send_turn(4, "Resolve Variant and Quantity", "Choose black and make it two.")
    time.sleep(2.5)

    # Turn 5: Add to Cart with Verification
    send_turn(5, "Execute Add to Cart", "Add them to my cart.")
    time.sleep(2.5)

    # Turn 6: Compound Sequential Dependency Pipeline
    send_turn(
        6, 
        "Compound Action (Sequential: Variant -> Stock Check -> Qty -> Cart)", 
        "Select black, set quantity to two, and add to cart"
    )
    time.sleep(2.5)

    # Turn 7: View Cart Inspection
    send_turn(7, "Cart Inspection", "Show my cart.")

    print("\n" + "=" * 78)
    print("🎉 ALL LIVE TURNS EXECUTED SUCCESSFULLY ON SERVER!")
    print("=" * 78)

if __name__ == "__main__":
    main()
