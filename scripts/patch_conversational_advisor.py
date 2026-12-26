with open('artemis/ai/conversational_advisor.py', 'r', encoding='utf-8') as f:
    text = f.read()

has_crlf = '\r\n' in text
text_lf = text.replace('\r\n', '\n')

old_chips = 'chips = ["Buy it now", "Add to cart", "Show cheaper alternative"]'
new_chips = 'chips = ["Buy it now", "Add to cart", "Add to Watchlist", "Make an offer"]'

assert old_chips in text_lf, 'old_chips not found'
text_lf = text_lf.replace(old_chips, new_chips)

old_ending = 'Let me know if you would like to proceed with this option or explore other listings!'
new_ending = 'Would you like to buy it now, add it to your cart, add it to your watchlist, or make an offer?'

assert old_ending in text_lf, 'old_ending not found'
text_lf = text_lf.replace(old_ending, new_ending)

final = text_lf.replace('\n', '\r\n') if has_crlf else text_lf

with open('artemis/ai/conversational_advisor.py', 'w', encoding='utf-8') as f:
    f.write(final)

print("Patch applied successfully to conversational_advisor.py")

