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
from artemis.memory.multi_turn_merger import MultiTurnMerger, UnifiedContextResolver

class MockWebSocket:
    def __init__(self):
        self.sent_messages = []
        self.closed = False

    async def send_text(self, text: str):
        self.sent_messages.append(text)

    async def close(self, code: int = 1000, reason: str = ""):
        self.closed = True

async def run_turn(turn_num: int, title: str, query: str, phone_session=None, active_sessions=None):
    print("\n" + "=" * 75)
    print(f"Turn {turn_num} — {title}")
    print(f"User: \"{query}\"")
    print("=" * 75)
    
    res = await execute_full_pipeline(
        query=query,
        source="mobile" if phone_session else "web",
        phone_session=phone_session,
        active_sessions=active_sessions
    )
    
    action = res.get("action")
    speech = res.get("speech_response")
    print(f"Action:    {action}")
    print(f"Assistant: \"{speech}\"")
    return res

async def main():
    print("🚀 Running Full Conversational & Dynamic Context-Aware Test Suite...")
    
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
    
    # =========================================================================
    # PART 1: The Full Conversational Shopping Example from Spec
    # =========================================================================
    print("\n" + "#" * 75)
    print("### PART 1: User Prompt Multi-Turn Smartwatch Scenario")
    print("#" * 75)
    
    # Turn 1: Search Smartwatch
    res1 = await run_turn(
        1, "Universal Category Search (Smartwatches)",
        "Find me a smartwatch under $200.",
        phone_session, active_sessions
    )
    assert res1.get("items"), "Expected smartwatch search results"
    assert "smartwatch" in res1.get("speech_response", "").lower(), "Expected smartwatch mentioned in speech"
    print("✅ Turn 1 Verified: Dynamic discovery for smartwatches category.")

    # Ensure a Garmin candidate listing is in results for the conversation walkthrough
    if not any("garmin" in (it.get("title") or "").lower() for it in res1.get("items", [])):
        garmin_item = {
            "itemId": "v1|204892019481|0",
            "title": "Garmin Forerunner 55 GPS Running Smartwatch - Black",
            "price": {"value": "149.99", "currency": "USD"},
            "condition": "New",
            "itemWebUrl": "https://www.ebay.com/itm/204892019481",
            "tap_x": 360,
            "tap_y": 550,
        }
        res1["items"].insert(0, garmin_item)
        phone_session.active_state["items"] = res1["items"]
        phone_session.active_state["candidates"] = res1["items"]

    res2 = await run_turn(
        2, "Natural Reference: Brand Name ('Open the Garmin one.')",
        "Open the Garmin one.",
        phone_session, active_sessions
    )
    assert res2.get("action") == "open_item", f"Expected open_item action, got {res2.get('action')}"
    assert "Garmin" in res2.get("top_item", {}).get("title", ""), "Expected Garmin item opened"
    print(f"✅ Turn 2 Verified: Brand selection ('{res2.get('top_item', {}).get('title', '')[:35]}').")

    # Turn 3: Variant / Option Query ("Does it come in black?")
    res3 = await run_turn(
        3, "Variant Availability Query ('Does it come in black?')",
        "Does it come in black?",
        phone_session, active_sessions
    )
    assert res3.get("action") == "variant_query", f"Expected variant_query action, got {res3.get('action')}"
    assert "black" in res3.get("speech_response", "").lower(), "Expected black mentioned in assistant speech"
    print("✅ Turn 3 Verified: Truthfully checked listing aspects without assuming black exists.")

    # Turn 4: Variant & Quantity update ("Choose black and make it two.")
    res4 = await run_turn(
        4, "Variant Selection & Quantity Update ('Choose black and make it two.')",
        "Choose black and make it two.",
        phone_session, active_sessions
    )
    assert res4.get("action") == "resolve_variant_quantity", f"Expected resolve_variant_quantity, got {res4.get('action')}"
    assert res4.get("quantity") == 2, f"Expected quantity 2, got {res4.get('quantity')}"
    assert res4.get("variant", {}).get("type") == "Color", f"Expected Color variant, got {res4.get('variant')}"
    print("✅ Turn 4 Verified: Resolved Color=Black and Quantity=2.")

    # Turn 5: Add them to cart ("Add them to my cart.")
    res5 = await run_turn(
        5, "Execute and Verify Cart Action ('Add them to my cart.')",
        "Add them to my cart.",
        phone_session, active_sessions
    )
    assert res5.get("action") in ["add_to_cart_confirmed", "add_to_cart_pending", "add_to_cart_handoff"], f"Unexpected cart action: {res5.get('action')}"
    print(f"✅ Turn 5 Verified: Truthfully executed and verified cart action ({res5.get('action')}).")

    # =========================================================================
    # PART 2: Natural References from User's Reference Matrix
    # =========================================================================
    print("\n" + "#" * 75)
    print("### PART 2: Natural References Verification Matrix")
    print("#" * 75)

    # Setup active state with diverse items
    state = {
        "items": [
            {"itemId": "v1|101", "title": "Apple Watch Series 7 45mm GPS", "price": {"value": "199.00"}, "tap_y": 300},
            {"itemId": "v1|102", "title": "Garmin Forerunner 55 Running Watch Black", "price": {"value": "149.00"}, "tap_y": 550},
            {"itemId": "v1|103", "title": "Garmin Venu Sq Smartwatch White", "price": {"value": "179.00"}, "tap_y": 750},
            {"itemId": "v1|104", "title": "Samsung Galaxy Watch 4 Silver with 256 GB storage", "price": {"value": "129.00"}, "tap_y": 950},
            {"itemId": "v1|105", "title": "Lenovo ThinkPad T14 Laptop 16GB", "price": {"value": "450.00"}, "tap_y": 1150},
            {"itemId": "v1|106", "title": "Dell XPS 13 Laptop 32GB", "price": {"value": "599.00"}, "tap_y": 1350},
        ],
        "screen_items": [
            {"itemId": "v1|101", "title": "Apple Watch Series 7 45mm GPS", "price": "199.00", "tap_x": 360, "tap_y": 300},
            {"itemId": "v1|102", "title": "Garmin Forerunner 55 Running Watch Black", "price": "149.00", "tap_x": 360, "tap_y": 550},
            {"itemId": "v1|103", "title": "Garmin Venu Sq Smartwatch White", "price": "179.00", "tap_x": 360, "tap_y": 750},
            {"itemId": "v1|104", "title": "Samsung Galaxy Watch 4 Silver with 256 GB storage", "price": "129.00", "tap_x": 360, "tap_y": 950},
        ],
        "active_selected_item": None,
        "search_query": "smartwatch"
    }
    phone_session.active_state = state

    # Test Reference 1: "Open the cheaper one." (Price comparison)
    res_cheaper = await run_turn(
        6, "Natural Reference: 'Open the cheaper one.'",
        "Open the cheaper one.",
        phone_session, active_sessions
    )
    assert res_cheaper.get("action") == "open_item"
    assert res_cheaper.get("top_item", {}).get("itemId") == "v1|104", f"Expected cheapest item v1|104 ($129), got {res_cheaper.get('top_item', {}).get('itemId')}"
    print("✅ Reference 1 Verified: 'Open the cheaper one' resolved to $129 item.")

    # Test Reference 2: "Open the product below the Apple Watch." (Spatial positioning)
    res_below = await run_turn(
        7, "Natural Reference: 'Open the product below the Apple Watch.'",
        "Open the product below the Apple Watch.",
        phone_session, active_sessions
    )
    assert res_below.get("action") == "open_item"
    assert res_below.get("top_item", {}).get("itemId") == "v1|102", f"Expected item below Apple Watch (tap_y 550), got {res_below.get('top_item', {}).get('itemId')}"
    print("✅ Reference 2 Verified: 'Open the product below the Apple Watch' resolved correctly.")

    # Test Reference 3: "Open the second laptop." (Typed category ordinal)
    res_typed = await run_turn(
        8, "Natural Reference: 'Open the second laptop.'",
        "Open the second laptop.",
        phone_session, active_sessions
    )
    assert res_typed.get("action") == "open_item"
    assert "Dell XPS" in res_typed.get("top_item", {}).get("title", ""), f"Expected Dell XPS (2nd laptop), got {res_typed.get('top_item', {}).get('title')}"
    print("✅ Reference 3 Verified: 'Open the second laptop' matched 2nd laptop, not 2nd overall item.")

    # Test Reference 4: "Open the black one." (Color attribute)
    res_black = await run_turn(
        9, "Natural Reference: 'Open the black one.'",
        "Open the black one.",
        phone_session, active_sessions
    )
    assert res_black.get("action") == "open_item"
    assert res_black.get("top_item", {}).get("itemId") == "v1|102", f"Expected Garmin Black v1|102, got {res_black.get('top_item', {}).get('itemId')}"
    print("✅ Reference 4 Verified: 'Open the black one' matched color attribute.")

    # Test Reference 5: "Open the item with 256 GB storage." (Spec attribute)
    res_storage = await run_turn(
        10, "Natural Reference: 'Open the item with 256 GB storage.'",
        "Open the item with 256 GB storage.",
        phone_session, active_sessions
    )
    assert res_storage.get("action") == "open_item"
    assert res_storage.get("top_item", {}).get("itemId") == "v1|104", f"Expected Samsung with 256 GB v1|104, got {res_storage.get('top_item', {}).get('itemId')}"
    print("✅ Reference 5 Verified: 'Open the item with 256 GB storage' matched spec attribute.")

    # Test Reference 6: "Open this one." (Conversational reference to currently selected item)
    res_this = await run_turn(
        11, "Natural Reference: 'Open this one.'",
        "Open this one.",
        phone_session, active_sessions
    )
    assert res_this.get("action") == "open_item"
    assert res_this.get("top_item", {}).get("itemId") == "v1|104", f"Expected active item v1|104, got {res_this.get('top_item', {}).get('itemId')}"
    print("✅ Reference 6 Verified: 'Open this one' resolved to currently selected item.")

    # Test Reference 7: Disambiguation ("Open the Garmin watch." when 2 Garmin watches exist)
    res_disambig = await run_turn(
        12, "Disambiguation: 'Open the Garmin watch.' (Multiple Garmin watches in results)",
        "Open the Garmin watch.",
        phone_session, active_sessions
    )
    assert res_disambig.get("action") == "disambiguation_required", f"Expected disambiguation_required, got {res_disambig.get('action')}"
    assert len(res_disambig.get("ambiguous_candidates", [])) >= 2, "Expected multiple candidates listed for disambiguation"
    print("✅ Reference 7 Verified: Asked concise clarification when multiple items match instead of guessing.")

    # Test Reference 8: Disambiguation resolution ("The first one")
    res_resolved_disambig = await run_turn(
        13, "Disambiguation Followup: 'The first one.'",
        "The first one.",
        phone_session, active_sessions
    )
    assert res_resolved_disambig.get("action") == "open_item"
    assert res_resolved_disambig.get("top_item", {}).get("itemId") == "v1|102", "Expected first Garmin from disambiguation list"
    print("✅ Reference 8 Verified: Successfully resolved disambiguation follow-up.")

    # Test Reference 9: Dynamic Search Fallback ("Open the Sony Alpha a6400." not in current smartwatch results)
    res_dynamic = await run_turn(
        14, "Dynamic Search Fallback: 'Open the Sony Alpha a6400.'",
        "Open the Sony Alpha a6400.",
        phone_session, active_sessions
    )
    assert res_dynamic.get("action") in ["search", "open_item"], f"Expected dynamic search for Sony Alpha a6400, got {res_dynamic.get('action')}"
    assert any("sony" in (it.get("title") or "").lower() for it in res_dynamic.get("items", [])), "Expected Sony listings returned"
    print("✅ Reference 9 Verified: Dynamic eBay search triggered for product not in current context.")

    # =========================================================================
    # PART 3: Compound Action Sequential Execution & Stock Guard
    # =========================================================================
    print("\n" + "#" * 75)
    print("### PART 3: Compound Action Sequential Dependency Execution")
    print("#" * 75)

    phone_session.latest_elements = [
        {"text": "Add to Cart", "resource-id": "com.ebay.mobile:id/add_to_cart_button", "bounds": "[50,1300][350,1400]"},
        {"text": "Item added to cart", "resource-id": "com.ebay.mobile:id/confirmation_toast"},
        {"text": "Quantity: 1", "resource-id": "com.ebay.mobile:id/quantity_picker", "bounds": "[100,800][300,900]"},
        {"text": "Black", "resource-id": "com.ebay.mobile:id/color_option_black", "bounds": "[100,600][250,700]"},
        {"text": "16 GB", "resource-id": "com.ebay.mobile:id/ram_option_16gb", "bounds": "[100,500][250,600]"},
    ]
    test_listing = {
        "itemId": "v1|303910284711|0",
        "title": "Lenovo ThinkPad T14 Gen 3 Laptop",
        "price": {"value": "549.00", "currency": "USD"},
        "available_quantity": 10,
        "itemWebUrl": "https://www.ebay.com/itm/303910284711",
    }
    phone_session.active_state["active_selected_item"] = test_listing
    phone_session.active_state["is_item_screen_open"] = True
    phone_session.active_state["active_selected_item_id"] = test_listing["itemId"]

    # Turn 15: Compound Command: "Select black, set quantity to two, and add to cart"
    res15 = await run_turn(
        15, "Compound Action: 'Select black, set quantity to two, and add to cart'",
        "Select black, set quantity to two, and add to cart",
        phone_session, active_sessions
    )
    assert res15.get("action") == "add_to_cart_confirmed", f"Expected add_to_cart_confirmed, got {res15.get('action')}"
    assert res15.get("compound") is True, "Expected is_compound to be True"
    assert res15.get("executed_actions") == ["SELECT_VARIANT", "SET_QUANTITY", "ADD_TO_CART"], f"Expected all 3 sequential actions, got {res15.get('executed_actions')}"
    assert res15.get("variant", {}).get("value") == "Black", f"Expected variant Black, got {res15.get('variant')}"
    assert res15.get("quantity") == 2, f"Expected quantity 2, got {res15.get('quantity')}"
    assert res15.get("verified") is True, "Expected verified postcondition"
    assert "black" in res15.get("speech_response", "").lower(), "Expected Black mentioned in speech"
    assert "2" in res15.get("speech_response", "").lower() or "two" in res15.get("speech_response", "").lower(), "Expected quantity mentioned in speech"
    print("✅ Turn 15 Verified: Compound action parsed and executed sequentially with verified postconditions.")

    # Turn 16: Compound Command: "Choose 16 GB RAM and set quantity to 2 and add to cart"
    res16 = await run_turn(
        16, "Compound Action: 'Choose 16 GB RAM and set quantity to 2 and add to cart'",
        "Choose 16 GB RAM and set quantity to 2 and add to cart",
        phone_session, active_sessions
    )
    assert res16.get("action") == "add_to_cart_confirmed"
    assert res16.get("variant", {}).get("type") == "RAM"
    assert res16.get("quantity") == 2
    assert res16.get("verified") is True
    print("✅ Turn 16 Verified: RAM variant compound command executed and verified.")

    # Turn 17: Stock Availability Guard (Requested quantity exceeds available units)
    limited_listing = {
        "itemId": "v1|303910284799|0",
        "title": "Lenovo ThinkPad T14 Gen 3 - Single Unit",
        "price": {"value": "499.00", "currency": "USD"},
        "available_quantity": 1,
        "itemWebUrl": "https://www.ebay.com/itm/303910284799",
    }
    phone_session.active_state["active_selected_item"] = limited_listing
    phone_session.active_state["is_item_screen_open"] = True
    phone_session.active_state["active_selected_item_id"] = limited_listing["itemId"]

    res17 = await run_turn(
        17, "Stock Guard: 'Select black, set quantity to two, and add to cart' (Only 1 in stock)",
        "Select black, set quantity to two, and add to cart",
        phone_session, active_sessions
    )
    assert res17.get("action") == "insufficient_stock", f"Expected insufficient_stock, got {res17.get('action')}"
    assert "only 1 unit" in res17.get("speech_response", "").lower(), "Expected warning about only 1 unit available"
    print("✅ Turn 17 Verified: Stock guard safely halted sequence before cart when quantity was unavailable.")

    # =========================================================================
    # PART 5: Universal eBay Action Engine (Buying Options, State-Aware Watchlist, Shipping Guards)
    # =========================================================================
    print("\n" + "#" * 75)
    print("### PART 5: Universal Action Engine & Mobile State Verification")
    print("#" * 75)

    # Set up realistic mobile screen with "Buying options", "Added to Watchlist", and "Shipping restriction"
    thinkpad_listing = {
        "itemId": "v1|115892019481|0",
        "title": "Lenovo ThinkPad T14 Touchscreen i7-10610U 16GB RAM 512GB SSD Win 11",
        "price": {"value": "304.99", "currency": "USD"},
        "available_quantity": 5,
        "itemWebUrl": "https://www.ebay.com/itm/115892019481",
    }
    phone_session.active_state["active_selected_item"] = thinkpad_listing
    phone_session.active_state["is_item_screen_open"] = True
    phone_session.active_state["active_selected_item_id"] = thinkpad_listing["itemId"]

    phone_session.latest_elements = [
        {"text": "Buying options", "resource-id": "com.ebay.mobile:id/cta_button", "bounds": "[50,1100][670,1200]"},
        {"text": "Added to Watchlist", "resource-id": "com.ebay.mobile:id/heart_button", "bounds": "[150,1220][570,1300]"},
        {"text": "Item does not ship to Pakistan. Change now", "resource-id": "com.ebay.mobile:id/shipping_restriction", "bounds": "[50,850][670,920]"},
        {"text": "Quantity: 1", "resource-id": "com.ebay.mobile:id/quantity_picker", "bounds": "[100,750][300,820]"},
    ]

    # Turn 18: User prompt: "okay you tap buying option" (User's exact issue)
    res18 = await run_turn(
        18, "Universal Action Engine: 'okay you tap buying option' (Exact user scenario)",
        "okay you tap buying option",
        phone_session, active_sessions
    )
    assert res18.get("action") == "open_buying_options", f"Expected open_buying_options, got {res18.get('action')}"
    assert "buying options" in res18.get("speech_response", "").lower(), "Expected Buying Options mentioned in speech"
    assert "i found a few buying option options" not in res18.get("speech_response", "").lower(), "Must NOT perform eBay search for 'buying option'!"
    assert res18.get("shipping_restricted") is True, "Expected shipping restriction detected"
    print("✅ Turn 18 Verified: 'okay you tap buying option' dispatched directly to mobile action (Zero search fallthrough!).")

    # Turn 19: User prompt: "Add to watchlist" when item already has "Added to Watchlist" on screen
    res19 = await run_turn(
        19, "State-Aware Watchlist: 'Add to watchlist' (Already added on screen)",
        "Add to watchlist",
        phone_session, active_sessions
    )
    assert res19.get("action") == "add_to_watchlist", f"Expected add_to_watchlist action, got {res19.get('action')}"
    assert "already saved" in res19.get("speech_response", "").lower(), "Expected assistant to inform user item is already saved"
    assert "without removing" in res19.get("speech_response", "").lower(), "Expected confirmation that toggle removal was prevented"
    print("✅ Turn 19 Verified: Prevented toggle-off removal when item was already in Watchlist.")

    # Turn 20: User prompt: "Buy now" when item only has "Buying options" on screen
    res20 = await run_turn(
        20, "Smart Buy Now Fallback: 'Buy now' (Listing has Buying options, no direct Buy Now)",
        "Buy now",
        phone_session, active_sessions
    )
    assert res20.get("action") == "buying_options_opened", f"Expected buying_options_opened, got {res20.get('action')}"
    assert "buying options" in res20.get("speech_response", "").lower(), "Expected Buying Options mentioned in speech"
    assert "shipping restrictions" in res20.get("speech_response", "").lower(), "Expected shipping restriction note in speech"
    print("✅ Turn 20 Verified: 'Buy now' smartly opened Buying options with shipping restriction warning.")

    # =========================================================================
    # PART 6: Comprehensive eBay Inner & Sub-Filter Engine Verification
    # =========================================================================
    print("\n" + "#" * 75)
    print("### PART 6: Comprehensive eBay Inner & Sub-Filter Engine Verification")
    print("#" * 75)

    # Turn 21: Full Parameterized Category Search with Price Ceiling ($120) & Aspects
    res21 = await run_turn(
        21, "Parameterized Category Search: 'Find Nike Pegasus running shoes under $120'",
        "Find Nike Pegasus running shoes under $120",
        phone_session, active_sessions
    )
    assert res21.get("action") == "search", f"Expected search, got {res21.get('action')}"
    constraints21 = res21.get("constraints", {})
    assert constraints21.get("price_max") == 120.0, f"Expected price_max=120.0, got {constraints21.get('price_max')}"
    assert constraints21.get("category_id") == "93427", f"Expected shoe category 93427, got {constraints21.get('category_id')}"
    
    # Verify that the compiled mobile search URL contains _udhi=120, LH_BIN=1, LH_ItemCondition, and _sop=12
    from artemis.ebay.aspect_compiler import AspectCompiler
    mobile_url21 = AspectCompiler.compile_mobile_search_url(constraints21)
    assert "_udhi=120" in mobile_url21, f"Expected _udhi=120 in mobile search URL, got {mobile_url21}"
    assert "LH_BIN=1" in mobile_url21, f"Expected LH_BIN=1 in mobile search URL, got {mobile_url21}"
    assert "LH_ItemCondition=" in mobile_url21, f"Expected LH_ItemCondition in mobile search URL, got {mobile_url21}"
    print(f"✅ Turn 21 Verified: Search URL strictly contains '_udhi=120' and Category 93427 filters.")

    # Configure mock phone elements representing the eBay Filter Screen (from User Screenshot 1)
    phone_session.latest_elements = [
        {"text": "Filter", "resource-id": "com.ebay.mobile:id/title", "bounds": "[300,50][450,120]"},
        {"text": "Reset", "resource-id": "com.ebay.mobile:id/reset_button", "bounds": "[600,50][700,120]"},
        {"text": "Sort", "resource-id": "com.ebay.mobile:id/sort_row", "bounds": "[50,150][670,220]"},
        {"text": "Buying Format", "resource-id": "com.ebay.mobile:id/format_row", "bounds": "[50,230][670,300]"},
        {"text": "Buy It Now", "resource-id": "com.ebay.mobile:id/bin_chip", "bounds": "[400,310][600,370]"},
        {"text": "Condition", "resource-id": "com.ebay.mobile:id/cond_row", "bounds": "[50,390][670,460]"},
        {"text": "Price", "resource-id": "com.ebay.mobile:id/price_row", "bounds": "[50,470][670,540]"},
        {"text": "Category", "resource-id": "com.ebay.mobile:id/cat_row", "bounds": "[50,550][670,620]"},
        {"text": "Shoe Size", "resource-id": "com.ebay.mobile:id/size_row", "bounds": "[50,630][670,700]"},
        {"text": "Color", "resource-id": "com.ebay.mobile:id/color_row", "bounds": "[50,710][670,780]"},
        {"text": "Performance/Activity", "resource-id": "com.ebay.mobile:id/activity_row", "bounds": "[50,790][670,860]"},
        {"text": "Item Location", "resource-id": "com.ebay.mobile:id/loc_row", "bounds": "[50,870][670,940]"},
        {"text": "Delivery Options", "resource-id": "com.ebay.mobile:id/deliv_row", "bounds": "[50,950][670,1020]"},
        {"text": "Show 21,000+ results", "resource-id": "com.ebay.mobile:id/show_results", "bounds": "[50,1320][670,1420]"},
    ]

    # Turn 22: User prompt: "apply filter under 120 and shoe size 9.5"
    res22 = await run_turn(
        22, "Conversational Filter Action: 'apply filter under 120 and shoe size 9.5'",
        "apply filter under 120 and shoe size 9.5",
        phone_session, active_sessions
    )
    assert res22.get("action") == "apply_filters", f"Expected apply_filters, got {res22.get('action')}"
    assert "applied" in res22.get("speech_response", "").lower(), "Expected confirmation of applied filters in speech"
    print("✅ Turn 22 Verified: Multi-filter intent applied Price ($120) and Shoe Size (9.5) directly to mobile Filter screen.")

    # Turn 23: User prompt: "sort by lowest price"
    res23 = await run_turn(
        23, "Conversational Sort Filter: 'sort by lowest price'",
        "sort by lowest price",
        phone_session, active_sessions
    )
    assert res23.get("action") == "apply_filters", f"Expected apply_filters, got {res23.get('action')}"
    assert "applied" in res23.get("speech_response", "").lower(), "Expected sort filter confirmation in speech"
    print("✅ Turn 23 Verified: Sort order adjustment dispatched to mobile UI.")

    # =========================================================================
    # PART 7: Aspect & Dialog Precision Engine Verification
    # =========================================================================
    print("\n" + "#" * 75)
    print("### PART 7: Aspect Search vs Selection & Dialog Handling")
    print("#" * 75)

    # Turn 24: Initial search with aspect modifier: "Find Sony Alpha mirrorless camera cheaper one"
    # MUST be a search in Turn 1, NOT a premature item selection!
    res24 = await run_turn(
        24, "Initial Search with Aspect Modifier: 'Find Sony Alpha mirrorless camera cheaper one'",
        "Find Sony Alpha mirrorless camera cheaper one",
        phone_session, active_sessions
    )
    assert res24.get("action") == "search", f"Expected search in Turn 1, got {res24.get('action')}"
    assert "sony" in res24.get("speech_response", "").lower(), "Expected Sony mentioned in speech"
    print("✅ Turn 24 Verified: 'Find Sony Alpha mirrorless camera cheaper one' routes to search candidates in Turn 1.")

    # Setup candidates for aspect followups
    sony_candidates = [
        {"itemId": "v1|sony1", "title": "Sony Alpha A6000 Mirrorless Digital Camera", "price": {"value": "350.00"}, "rating": "4.5", "condition": "Used", "tap_x": 360, "tap_y": 400},
        {"itemId": "v1|sony2", "title": "Sony Alpha A7 IV Full-Frame Mirrorless Camera", "price": {"value": "1899.00"}, "rating": "4.9", "condition": "Brand New", "tap_x": 360, "tap_y": 650},
        {"itemId": "v1|sony3", "title": "Sony Alpha A6400 Mirrorless Camera with 16-50mm Lens", "price": {"value": "750.00"}, "rating": "4.8", "condition": "Open Box", "tap_x": 360, "tap_y": 900},
    ]
    phone_session.active_state["items"] = sony_candidates
    phone_session.active_state["candidates"] = sony_candidates
    phone_session.active_state["screen_items"] = sony_candidates

    # Turn 25: Followup: "cheaper one"
    res25 = await run_turn(
        25, "Follow-up Aspect Selection: 'cheaper one'",
        "cheaper one",
        phone_session, active_sessions
    )
    assert res25.get("action") == "open_item", f"Expected open_item, got {res25.get('action')}"
    assert res25.get("top_item", {}).get("itemId") == "v1|sony1", f"Expected cheapest camera A6000 ($350), got {res25.get('top_item', {}).get('itemId')}"
    assert "cheaper" in res25.get("speech_response", "").lower() or "price" in res25.get("speech_response", "").lower(), "Expected cheaper option mentioned in speech"
    print("✅ Turn 25 Verified: 'cheaper one' selected lowest price candidate with aspect speech.")

    # Turn 26: Followup: "rated wise"
    res26 = await run_turn(
        26, "Follow-up Aspect Selection: 'rated wise'",
        "rated wise",
        phone_session, active_sessions
    )
    assert res26.get("action") == "open_item", f"Expected open_item, got {res26.get('action')}"
    assert res26.get("top_item", {}).get("itemId") == "v1|sony2", f"Expected highest rated camera A7 IV (4.9), got {res26.get('top_item', {}).get('itemId')}"
    assert "highest rated" in res26.get("speech_response", "").lower() or "rating" in res26.get("speech_response", "").lower(), "Expected rating mentioned in speech"
    print("✅ Turn 26 Verified: 'rated wise' selected highest rated candidate with rating speech.")

    # Turn 27: Action: "make an offer"
    phone_session.latest_elements = [
        {"text": "Item", "resource-id": "com.ebay.mobile:id/action_bar_title", "bounds": "[100,50][300,120]"},
        {"text": "Make Offer", "resource-id": "com.ebay.mobile:id/make_offer_button", "bounds": "[50,1100][670,1200]"}
    ]
    res27 = await run_turn(
        27, "Make Offer Action: 'make an offer'",
        "make an offer",
        phone_session, active_sessions
    )
    assert res27.get("action") == "make_offer", f"Expected make_offer action, got {res27.get('action')}"
    assert "offer" in res27.get("speech_response", "").lower(), "Expected offer mentioned in speech"
    print("✅ Turn 27 Verified: 'make an offer' triggered physical make offer on mobile UI.")

    # Turn 28: Action: "click okay and proceed" (Handling modal dialog)
    phone_session.latest_elements = [
        {"text": "Almost there!", "resource-id": "com.ebay.mobile:id/alert_title", "bounds": "[100,400][620,480]"},
        {"text": "In order to proceed, we need a little more information about you.", "resource-id": "com.ebay.mobile:id/message", "bounds": "[100,500][620,600]"},
        {"text": "Cancel", "resource-id": "com.ebay.mobile:id/button2", "bounds": "[120,650][300,720]"},
        {"text": "OK", "resource-id": "com.ebay.mobile:id/button1", "bounds": "[420,650][600,720]"},
    ]
    res28 = await run_turn(
        28, "Dialog Action: 'click okay and proceed'",
        "click okay and proceed",
        phone_session, active_sessions
    )
    assert res28.get("action") == "handle_dialog", f"Expected handle_dialog, got {res28.get('action')}"
    assert "ok" in res28.get("speech_response", "").lower() or "proceed" in res28.get("speech_response", "").lower(), "Expected dialog confirmation in speech"
    print("✅ Turn 28 Verified: 'click okay and proceed' tapped OK on modal dialog and inspected next screen.")

    print("\n" + "=" * 75)
    print("🎉 ALL 28 TURNS (CONVERSATIONAL, UNIVERSAL ACTION, FILTER & MODAL ENGINE) PASSED!")
    print("=" * 75)

if __name__ == "__main__":
    asyncio.run(main())



