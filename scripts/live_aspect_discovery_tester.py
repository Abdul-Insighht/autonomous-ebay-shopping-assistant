"""
Live Server Turn Tester for Phase 3:
Tests Inventory-Grounded Adaptive Aspect Discovery and 'I don't know' handling live.
"""

import json
import sys
import time
import urllib.request
from datetime import datetime

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

SERVER_URL = "http://localhost:8000/api/search"


def send_turn(turn_num: int, title: str, query: str, session_id: str = "aspect_session_live_1"):
    print("\n" + "=" * 80)
    print(f"🔹 TURN {turn_num}: {title}")
    print(f"🗣️  User Query: \"{query}\"")
    print("=" * 80)

    payload = json.dumps({"query": query, "session_id": session_id}).encode("utf-8")
    req = urllib.request.Request(
        SERVER_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "x-auth-token": "artemis_secure_token_2026",
        }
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
            chips = data.get("suggested_chips") or data.get("interactive_chips") or []
            aspect_disc = data.get("aspect_discovery")

            print(f"⚡ Pipeline Latency:   {elapsed:.1f}ms")
            print(f"🎯 Action Resolved:    {action}")
            print(f"📦 Items Available:    {len(items)} (Verified: {verified_count})")
            print(f"📢 Assistant Spoke:    \"{speech}\"")

            if chips:
                chip_labels = [c.get("label", str(c)) if isinstance(c, dict) else str(c) for c in chips[:6]]
                print(f"💡 Interactive Chips:  {chip_labels}")

            if aspect_disc:
                pri = aspect_disc.get("primary_aspect")
                if pri:
                    print(f"🔬 Discovered Aspect:  {pri.get('aspect_name')} (Recommended: {pri.get('recommended_value')})")
                    print(f"📝 Rationale:          {pri.get('recommendation_reason')}")

            print("✅ Turn Completed Successfully.")
            return data
    except Exception as e:
        print(f"❌ Error during turn execution: {e}")
        return None


def main():
    print("🚀 Starting LIVE Phase 3 Aspect Discovery & Consultation Verification...")
    print(f"Target Server: {SERVER_URL}")
    print("Timestamp:     " + datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    session_laptop = f"session_laptop_{int(time.time())}"
    session_shoes = f"session_shoes_{int(time.time())}"

    # Turn 1: Broad Query with Purpose (Laptop Session)
    t1 = send_turn(
        1,
        "Broad Purpose Discovery (Laptop Session)",
        "I need a laptop for university software engineering.",
        session_id=session_laptop
    )
    time.sleep(2.0)

    # Turn 2: Non-Technical User Delegates Choice (Laptop Session)
    t2 = send_turn(
        2,
        "Non-Technical Delegation ('I don't know / You suggest')",
        "I don't know much about RAM or specs. What do you suggest?",
        session_id=session_laptop
    )
    time.sleep(2.0)

    # Turn 3: Non-Tech Category (Running Shoes Session)
    t3 = send_turn(
        3,
        "Category Agnostic Verification (Running Shoes Session)",
        "Looking for running shoes for daily morning jogs.",
        session_id=session_shoes
    )

    print("\n" + "=" * 80)
    print("🎉 PHASE 3 LIVE VERIFICATION COMPLETE!")
    print("=" * 80)


if __name__ == "__main__":
    main()
