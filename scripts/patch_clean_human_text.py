with open('artemis/ai/conversational_advisor.py', 'r', encoding='utf-8') as f:
    text = f.read()

has_crlf = '\r\n' in text
text_lf = text.replace('\r\n', '\n')

old_code = '''        # Strip developer jargon & narrow down
        cleaned = re.sub(r"\\bwe\\s+can\\s+(?:easily\\s+|further\\s+)?narrow\\s+(?:these\\s+)?down[^.?!]*[.?!]?", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\\b(?:would\\s+you\\s+like\\s+to\\s+)?(?:apply\\s+(?:any|one)\\s+of\\s+those\\s+filters|hear\\s+more\\s+details|add\\s+(?:one\\s+of\\s+these|them|one|it)\\s+to\\s+your\\s+cart)[^.?!]*\\??", "", cleaned, flags=re.I)
        cleaned = re.sub(r",?\\s*(?:or\\s+)?add\\s+(?:one\\s+of\\s+these|them|one|it)\\s+to\\s+your\\s+cart\\b\\??", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\\bhear\\s+more\\s+details\\s+about\\s+(?:one\\s+of\\s+these|either\\s+option|this\\s+option),?\\s*", "", cleaned, flags=re.I)'''

new_code = '''        # Strip developer jargon & narrow down
        cleaned = re.sub(r"\\bwe\\s+can\\s+(?:easily\\s+|further\\s+)?narrow\\s+(?:these\\s+)?down[^.?!]*[.?!]?", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\\b(?:would\\s+you\\s+like\\s+to\\s+)?(?:apply\\s+(?:any|one)\\s+of\\s+those\\s+filters|hear\\s+more\\s+details)[^.?!]*\\??", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\\bhear\\s+more\\s+details\\s+about\\s+(?:one\\s+of\\s+these|either\\s+option|this\\s+option),?\\s*", "", cleaned, flags=re.I)'''

assert old_code in text_lf, 'old_code not found'
text_lf = text_lf.replace(old_code, new_code)

final = text_lf.replace('\n', '\r\n') if has_crlf else text_lf

with open('artemis/ai/conversational_advisor.py', 'w', encoding='utf-8') as f:
    f.write(final)

print("Fixed clean_human_text in conversational_advisor.py")

