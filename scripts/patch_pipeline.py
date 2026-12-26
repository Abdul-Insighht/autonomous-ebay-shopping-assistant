with open('artemis/gateway/pipeline.py', 'r', encoding='utf-8') as f:
    content = f.read()

has_crlf = '\r\n' in content
content_lf = content.replace('\r\n', '\n')

# 1. Update TurnIntentClassifier.classify call in Stage 1 to pass active_items
old_classify_call = '''    turn_meta = TurnIntentClassifier.classify(clean_q, active_intent, pending_slot)'''

new_classify_call = '''    active_items = active_state.get("items") or active_state.get("screen_items") or []
    if not active_items and active_intent:
        active_items = db_manager.get_cached_catalog(active_intent.get("intent_id"))
        if active_items:
            active_state["items"] = active_items

    turn_meta = TurnIntentClassifier.classify(clean_q, active_intent, pending_slot, active_items=active_items)'''

assert old_classify_call in content_lf, "old_classify_call not found"
content_lf = content_lf.replace(old_classify_call, new_classify_call)

# 2. Add ASPECT_INQUIRY handler before NEW_INTENT
target_before_new_intent = '''    # If this is a brand new product or topic shift, immediately flush previous product state & screen cache
    if msg_type == "NEW_INTENT":'''

aspect_inquiry_block = '''    # Handle Aspect Inquiries (e.g. "suggest some available brnad", "what brands are available")
    if msg_type == "ASPECT_INQUIRY":
        log_event("STAGE 1", f"💡 Aspect Inquiry detected for '{detected_prod}': '{clean_q}'")
        int_resp = CategoryInterviewer.handle_aspect_inquiry(clean_q, active_state)
        sp_text = re.sub(r"\\*+", "", int_resp["speech_response"])
        chips = int_resp.get("suggested_chips", [])
        
        aspect_res = {
            "query": clean_q,
            "speech_response": sp_text,
            "suggested_chips": chips,
            "consultation_mode": "CATEGORY_INTERVIEW",
            "interview_category": active_state.get("pending_category") or detected_prod,
            "status": "awaiting_interview_response",
            "raw_query": clean_q,
            "items": active_state.get("items", []),
            "verified_count": len(active_state.get("items", [])),
            "constraints": active_state,
        }

        if target_sessions:
            for sess in target_sessions:
                try:
                    await sess.send_json({"type": "speak", "text": sp_text})
                except Exception as exc:
                    log_event("MOBILE EXEC", f"Could not deliver speech: {exc}")

        await broadcast_to_dashboards({
            "type": "speech_update",
            "speech": sp_text,
        })
        await broadcast_to_dashboards({
            "type": "search_result",
            "data": aspect_res,
        })
        return aspect_res

    # If this is a brand new product or topic shift, immediately flush previous product state & screen cache
    if msg_type == "NEW_INTENT":'''

assert target_before_new_intent in content_lf, "target_before_new_intent not found"
content_lf = content_lf.replace(target_before_new_intent, aspect_inquiry_block)

# 3. Update is_new_search exclusion list to include ASPECT_INQUIRY
old_new_search_cond = '''    is_new_search = (msg_type == "NEW_INTENT") or (
        msg_type not in ("DETAIL_QUERY", "COMPARE_QUERY", "RESUME_INTENT", "MOBILE_ACTION")
        and not has_active_interview
        and (plan.has("SEARCH") or MultiTurnMerger.is_new_search_query(clean_q, active_state))
    )'''

new_new_search_cond = '''    is_new_search = (msg_type == "NEW_INTENT") or (
        msg_type not in ("DETAIL_QUERY", "COMPARE_QUERY", "RESUME_INTENT", "MOBILE_ACTION", "ASPECT_INQUIRY")
        and not has_active_interview
        and (plan.has("SEARCH") or MultiTurnMerger.is_new_search_query(clean_q, active_state))
    )'''

assert old_new_search_cond in content_lf, "old_new_search_cond not found"
content_lf = content_lf.replace(old_new_search_cond, new_new_search_cond)

# 4. In Section 2, restore items from DB if memory was cleared or reconnected
old_section2_start = '''    if not is_new_search and not plan.has("ADD_TO_CART") and not plan.has("BUY_CHECKOUT") and (plan.has("SELECT_ITEM") or MultiTurnMerger.is_select_and_open_intent(clean_q, active_state)):
        # If memory items are empty or only contain dummy items, refresh from live phone screen'''

new_section2_start = '''    if not is_new_search and not plan.has("ADD_TO_CART") and not plan.has("BUY_CHECKOUT") and (plan.has("SELECT_ITEM") or MultiTurnMerger.is_select_and_open_intent(clean_q, active_state)):
        # Restore cached items from database if session memory is empty
        if not active_state.get("items") and active_state.get("intent_id"):
            db_items = db_manager.get_cached_catalog(active_state["intent_id"])
            if db_items:
                active_state["items"] = db_items
                log_event("DATABASE", f"Restored {len(db_items)} items from database catalog cache.")
        # If memory items are empty or only contain dummy items, refresh from live phone screen'''

assert old_section2_start in content_lf, "old_section2_start not found"
content_lf = content_lf.replace(old_section2_start, new_section2_start)

# 5. Persist items to database after search / screening
old_mobile_verif_check = '''                    result["items"] = items
                    constraints["items"] = items
            mobile = result.get("mobile_verification")'''

new_mobile_verif_check = '''                    result["items"] = items
                    constraints["items"] = items

            # Persist filtered and verified items into SQLite / PostgreSQL catalog cache
            active_intent_id = active_state.get("intent_id")
            if active_intent_id and items:
                try:
                    q_ver = active_state.get("query_version", 1)
                    db_manager.save_catalog_cache(active_intent_id, q_ver, items)
                    db_manager.update_shopping_intent(active_intent_id, {"cached_catalog": items})
                    log_event("DATABASE", f"💾 Persisted {len(items)} items to catalog cache for intent '{active_intent_id}' (v{q_ver})")
                except Exception as db_err:
                    log_event("DATABASE", f"Warning: Failed to save catalog cache: {db_err}")

            mobile = result.get("mobile_verification")'''

assert old_mobile_verif_check in content_lf, "old_mobile_verif_check not found"
content_lf = content_lf.replace(old_mobile_verif_check, new_mobile_verif_check)

final = content_lf.replace('\n', '\r\n') if has_crlf else content_lf

with open('artemis/gateway/pipeline.py', 'w', encoding='utf-8') as f:
    f.write(final)

print("Patch applied successfully to pipeline.py")

