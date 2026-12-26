with open('artemis/ai/category_interviewer.py', 'r', encoding='utf-8') as f:
    text = f.read()

has_crlf = '\r\n' in text
text_lf = text.replace('\r\n', '\n')

target = '''                if found_brand:
                    active_state["preferred_brand"] = found_brand'''

replacement = '''                if found_brand:
                    active_state["preferred_brand"] = found_brand
                    active_state["search_query"] = f"{found_brand} {pending_cat}"'''

assert target in text_lf, 'target not found'
text_lf = text_lf.replace(target, replacement, 1)

final = text_lf.replace('\n', '\r\n') if has_crlf else text_lf

with open('artemis/ai/category_interviewer.py', 'w', encoding='utf-8') as f:
    f.write(final)
print('Updated search_query on brand selection')

