with open('artemis/ai/category_interviewer.py', 'r', encoding='utf-8') as f:
    text = f.read()

has_crlf = '\r\n' in text
text_lf = text.replace('\r\n', '\n')

old_block = '''                if found_brand:
                    active_state["preferred_brand"] = found_brand
                b_str = f"under ${int(budget_val)}" if budget_val else "in your budget"
                active_state["interview_ack_speech"] = f"I'll look for {pending_cat} options {b_str} prioritizing quality and value."'''

new_block = '''                if found_brand:
                    active_state["preferred_brand"] = found_brand
                    active_state["search_query"] = f"{found_brand} {pending_cat}"
                b_str = f"under ${int(budget_val)}" if budget_val else "in your budget"
                brand_display = f"{found_brand} " if found_brand else ""
                active_state["interview_ack_speech"] = f"I'll look for {brand_display}{pending_cat} options {b_str} prioritizing quality and value."'''

assert old_block in text_lf, 'old_block not found'
text_lf = text_lf.replace(old_block, new_block)

final = text_lf.replace('\n', '\r\n') if has_crlf else text_lf

with open('artemis/ai/category_interviewer.py', 'w', encoding='utf-8') as f:
    f.write(final)

print("Updated search_query in universal fallback")

