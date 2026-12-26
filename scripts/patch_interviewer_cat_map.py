with open('artemis/ai/category_interviewer.py', 'r', encoding='utf-8') as f:
    text = f.read()

has_crlf = '\r\n' in text
text_lf = text.replace('\r\n', '\n')

old_check = '''        pending_cat = active_state.get("pending_category")
        if not pending_cat or pending_cat not in cls.CATEGORIES:
            return None'''

new_check = '''        pending_cat = active_state.get("pending_category")
        if pending_cat and pending_cat not in cls.CATEGORIES:
            if "vacuum" in pending_cat:
                pending_cat = "vacuum cleaner"
                active_state["pending_category"] = "vacuum cleaner"
            elif "phone holder" in pending_cat:
                pending_cat = "car accessories"
                active_state["pending_category"] = "car accessories"

        if not pending_cat or pending_cat not in cls.CATEGORIES:
            return None'''

assert old_check in text_lf, 'old_check not found'
text_lf = text_lf.replace(old_check, new_check)

final = text_lf.replace('\n', '\r\n') if has_crlf else text_lf

with open('artemis/ai/category_interviewer.py', 'w', encoding='utf-8') as f:
    f.write(final)

print("Mapped car vacuum to vacuum cleaner in category_interviewer.py")

