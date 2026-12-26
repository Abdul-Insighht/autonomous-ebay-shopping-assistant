with open('artemis/memory/multi_turn_merger.py', 'r', encoding='utf-8') as f:
    content = f.read()

has_crlf = '\r\n' in content
content_lf = content.replace('\r\n', '\n')

# 1. Update SELECT_OPEN_PATTERNS to include demonstrative selection phrases
old_pat = '''    # 2. Select & Open Item (User chooses which deal to view)
    SELECT_OPEN_PATTERNS = [
        r"\\b(i\\s+want\\s+(this|that|the|it|one))\\b",'''

new_pat = '''    # 2. Select & Open Item (User chooses which deal to view)
    SELECT_OPEN_PATTERNS = [
        r"\\b(?:i\\s+want|want|choose|pick|take|get|like)\\s+(?:this|that|the|it|one)\\b",
        r"^(?:this|that|it)(?:\\s+(?:one|item))?$",
        r"^(?:the\\s+)?(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|top)(?:\\s+(?:one|item|option|deal))?$",
        r"\\b(i\\s+want\\s+(this|that|the|it|one))\\b",'''

assert old_pat in content_lf, "old_pat not found"
content_lf = content_lf.replace(old_pat, new_pat)

# 2. In is_select_and_open_intent, add UnifiedContextResolver resolution check
old_candidate_match = '''        # 3. If active_state has candidates, match against item titles or prices
        if active_state and active_state.get("items"):
            items = active_state.get("items", [])'''

new_candidate_match = '''        # 3. Check against candidate items (supports partial/half titles like 'The Pavilion one', '840 G7', 'EliteBook')
        if active_state and (active_state.get("items") or active_state.get("screen_items")):
            res = UnifiedContextResolver.resolve(clean_p, active_state)
            if res.get("status") == "resolved" and res.get("match_type") not in ("active_item_checkout", "top_candidate_checkout"):
                return True

        # 3B. If active_state has candidates, match against item titles or prices
        if active_state and active_state.get("items"):
            items = active_state.get("items", [])'''

assert old_candidate_match in content_lf, "old_candidate_match not found"
content_lf = content_lf.replace(old_candidate_match, new_candidate_match)

# 3. In UnifiedContextResolver line 1523, fix loose checkout pattern
old_checkout = '''        # 6B. Buy / Checkout Intent reference ("buy", "i want to buy", "buy now", "purchase", "checkout")
        if MultiTurnMerger.is_buy_checkout_intent(clean_p, active_state) or any(w in clean_p for w in ["buy", "purchase", "checkout", "order"]):'''

new_checkout = '''        # 6B. Buy / Checkout Intent reference ("buy", "i want to buy", "buy now", "purchase", "checkout")
        if MultiTurnMerger.is_buy_checkout_intent(clean_p, active_state):'''

assert old_checkout in content_lf, "old_checkout not found"
content_lf = content_lf.replace(old_checkout, new_checkout)

final = content_lf.replace('\n', '\r\n') if has_crlf else content_lf

with open('artemis/memory/multi_turn_merger.py', 'w', encoding='utf-8') as f:
    f.write(final)

print("Patch applied successfully to multi_turn_merger.py")

