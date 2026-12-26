import re

with open('artemis/ai/category_interviewer.py', 'r', encoding='utf-8') as f:
    content = f.read()

has_crlf = '\r\n' in content
content_lf = content.replace('\r\n', '\n')

# 1. Add CATEGORY_POPULAR_BRANDS to CategoryInterviewer class
class_header = 'class CategoryInterviewer:\n'
category_popular_brands_code = '''class CategoryInterviewer:
    """
    Comprehensive Category Interview Engine covering all standard categories and multi-turn conversational flows.
    """

    CATEGORY_POPULAR_BRANDS = {
        "car vacuum": ["Dyson", "Shark", "DEWALT", "Dirt Devil", "Armor All", "Bissell", "Black+Decker"],
        "vacuum cleaner": ["Dyson", "Shark", "Bissell", "Hoover", "iRobot", "Eureka", "DEWALT"],
        "laptop": ["Dell", "HP", "Lenovo", "Apple", "ASUS", "Acer"],
        "gaming laptop": ["ASUS ROG", "Lenovo Legion", "Dell Alienware", "Acer Predator", "MSI", "HP Omen"],
        "smartphone": ["Apple iPhone", "Samsung Galaxy", "Google Pixel", "Motorola", "OnePlus", "Xiaomi"],
        "headphones": ["Sony", "Bose", "Apple", "Sennheiser", "JBL", "Beats"],
        "smartwatch": ["Apple Watch", "Samsung Galaxy Watch", "Garmin", "Fitbit", "Casio"],
        "phone holder": ["Lamicall", "iOttie", "Belkin", "Baseus", "UGREEN", "Spigen", "Anker"],
        "microwave": ["Toshiba", "Panasonic", "Breville", "GE", "Sharp", "Samsung"],
        "shoes": ["Nike", "Adidas", "Jordan", "New Balance", "Puma", "Brooks", "Asics"],
        "sneakers": ["Nike", "Adidas", "Jordan", "New Balance", "Converse", "Vans"],
        "gaming mouse": ["Logitech", "Razer", "Corsair", "SteelSeries", "Glorious"],
        "monitor": ["Dell", "LG", "Samsung", "ASUS", "Acer", "BenQ", "HP"],
        "camera": ["Sony", "Canon", "Nikon", "Fujifilm", "Panasonic"],
        "dash cam": ["Garmin", "Nextbase", "Vantrue", "VIOFO", "Rove", "70mai"],
        "printer": ["HP", "Canon", "Epson", "Brother"],
    }
'''

assert 'class CategoryInterviewer:\n' in content_lf, "class CategoryInterviewer not found"
content_lf = content_lf.replace(
    '''class CategoryInterviewer:
    """
    Comprehensive Category Interview Engine covering all 40 standard categories and multi-turn conversational flows.
    Follows the Golden Rules:
    1. Broad product request -> Ask EXACTLY ONE useful category-specific question.
    2. Specific product request -> Search directly (do not ask unnecessary questions).
    3. User doesn't know specifications -> Recommend suitable specifications and ask budget.
    4. Multi-turn interview follow-up -> Progress from use-case -> recommended specs -> brand/budget -> search.
    """''',
    category_popular_brands_code.strip()
)

# 2. Update universal dynamic fallback chips in get_interview_response
old_dynamic_fallback = '''            # Universal dynamic fallback for any sub-intent across all categories
            return {
                "speech_response": f"For {sub_intent} {cat_key}, what is your target budget, or do you have a preferred brand?",
                "suggested_chips": ["Under $100", "Under $200", "Under $500", "Top rated"],
                "consultation_mode": "CATEGORY_INTERVIEW",
                "is_interview": True,
                "interview_category": cat_key,
                "interview_stage": "brand_budget",
                "search_query": f"{sub_intent} {cat_key}",
            }'''

new_dynamic_fallback = '''            # Universal dynamic fallback for any sub-intent across all categories
            pop_brands = cls.CATEGORY_POPULAR_BRANDS.get(f"{sub_intent} {cat_key}") or cls.CATEGORY_POPULAR_BRANDS.get(cat_key) or []
            brand_chips = pop_brands[:3] if pop_brands else []
            return {
                "speech_response": f"For {sub_intent} {cat_key}, what is your target budget, or do you have a preferred brand?",
                "suggested_chips": brand_chips + ["Under $50", "Under $100", "Top rated"],
                "consultation_mode": "CATEGORY_INTERVIEW",
                "is_interview": True,
                "interview_category": cat_key,
                "interview_stage": "brand_budget",
                "search_query": f"{sub_intent} {cat_key}",
            }'''

assert old_dynamic_fallback in content_lf, "old_dynamic_fallback not found"
content_lf = content_lf.replace(old_dynamic_fallback, new_dynamic_fallback)

# 3. Add handle_aspect_inquiry method
aspect_inquiry_method = '''    @classmethod
    def handle_aspect_inquiry(cls, query: str, active_state: Dict[str, Any], target_aspect: str = "Brand") -> Dict[str, Any]:
        """
        Answers inquiries about available brands/options on the active category without wiping context or searching raw words.
        """
        pending_cat = (
            active_state.get("pending_category")
            or active_state.get("product_category")
            or "car vacuum"
        )
        q_low = (query or "").lower().strip()
        from artemis.gateway.turn_classifier import TurnIntentClassifier
        det_cat = TurnIntentClassifier.detect_product_category(q_low)
        if det_cat:
            pending_cat = det_cat

        cat_display = pending_cat
        if "vacuum" in pending_cat and "car" in q_low:
            pending_cat = "car vacuum"
            cat_display = "car vacuum cleaners"
        elif pending_cat == "car vacuum":
            cat_display = "car vacuum cleaners"
        elif pending_cat == "laptop":
            cat_display = "laptops"
        elif pending_cat == "smartphone":
            cat_display = "smartphones"

        pop_brands = cls.CATEGORY_POPULAR_BRANDS.get(pending_cat) or cls.CATEGORY_POPULAR_BRANDS.get(pending_cat.replace("car ", "")) or ["Top Rated Brands", "Popular Options"]
        top_brands_str = ", ".join(pop_brands[:4])
        last_brand = pop_brands[4] if len(pop_brands) > 4 else pop_brands[-1]

        speech = (
            f"For {cat_display}, popular brands include {top_brands_str}, and {last_brand}. "
            f"Which brand do you prefer, or what budget do you have in mind?"
        )
        suggested_chips = pop_brands[:5] + ["Under $50", "Under $100"]

        active_state["pending_category"] = pending_cat
        active_state["interview_stage"] = "brand_budget"
        active_state["pending_slot"] = {
            "slot_type": "brand",
            "offered_options": pop_brands
        }

        return {
            "speech_response": speech,
            "suggested_chips": suggested_chips,
            "consultation_mode": "CATEGORY_INTERVIEW",
            "is_interview": True,
            "interview_category": pending_cat,
            "interview_stage": "brand_budget",
            "search_query": pending_cat,
        }
'''

# Insert handle_aspect_inquiry right before handle_interview_followup
target_fh = '    @classmethod\n    def handle_interview_followup'
assert target_fh in content_lf, "handle_interview_followup not found"
content_lf = content_lf.replace(target_fh, aspect_inquiry_method + '\n' + target_fh)

# 4. In handle_interview_followup, intercept aspect inquiry and broaden brand list
old_fh_start = '''    @classmethod
    def handle_interview_followup(cls, query: str, active_state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Processes subsequent turns when an interview is in progress.
        Maps the user's reply to recommended specs, brand questions, or search execution.
        Follows the sequential conversation flow:
        - Turn 1: Broad category inquiry -> Ask one primary factor/use-case question
        - Turn 2: User specifies primary factor -> Recommend hardware specs & ask budget/brand
        - Turn 3: User specifies budget/brand -> Synthesize acknowledge speech & execute search
        """
        pending_cat = active_state.get("pending_category")
        if not pending_cat or pending_cat not in cls.CATEGORIES:
            return None

        q_low = (query or "").lower().strip()'''

new_fh_start = '''    @classmethod
    def handle_interview_followup(cls, query: str, active_state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Processes subsequent turns when an interview is in progress.
        Maps the user's reply to recommended specs, brand questions, or search execution.
        Follows the sequential conversation flow:
        - Turn 1: Broad category inquiry -> Ask one primary factor/use-case question
        - Turn 2: User specifies primary factor -> Recommend hardware specs & ask budget/brand
        - Turn 3: User specifies budget/brand -> Synthesize acknowledge speech & execute search
        """
        from artemis.gateway.turn_classifier import TurnIntentClassifier
        if TurnIntentClassifier.is_aspect_inquiry(query):
            return cls.handle_aspect_inquiry(query, active_state)

        pending_cat = active_state.get("pending_category")
        if not pending_cat or pending_cat not in cls.CATEGORIES:
            return None

        q_low = (query or "").lower().strip()'''

assert old_fh_start in content_lf, "old_fh_start not found"
content_lf = content_lf.replace(old_fh_start, new_fh_start)

# 5. Expand brand extraction list in handle_interview_followup
old_brand_list = '''        # Brand extraction helper
        brands = ["dell", "hp", "lenovo", "apple", "asus", "acer", "msi", "samsung", "sony", "google", "bose", "logitech", "razer", "canon", "nikon"]
        found_brand = None
        for b in brands:
            if re.search(rf"\\b{b}\\b", q_low):
                found_brand = b.capitalize()
                break'''

new_brand_list = '''        # Brand extraction helper (dynamically covering category and offered options)
        known_brands = set(["dell", "hp", "lenovo", "apple", "asus", "acer", "msi", "samsung", "sony", "google", "bose", "logitech", "razer", "canon", "nikon"])
        for b_list in cls.CATEGORY_POPULAR_BRANDS.values():
            for b in b_list:
                known_brands.add(b.lower().split()[0])
                known_brands.add(b.lower())
        offered = (active_state.get("pending_slot") or {}).get("offered_options", [])
        for o in offered:
            known_brands.add(str(o).lower())

        found_brand = None
        for b in sorted(known_brands, key=len, reverse=True):
            if re.search(rf"\\b{re.escape(b)}\\b", q_low):
                found_brand = b.title()
                break'''

assert old_brand_list in content_lf, "old_brand_list not found"
content_lf = content_lf.replace(old_brand_list, new_brand_list)

if has_crlf:
    final_content = content_lf.replace('\n', '\r\n')
else:
    final_content = content_lf

with open('artemis/ai/category_interviewer.py', 'w', encoding='utf-8') as f:
    f.write(final_content)

print("Patch applied successfully to category_interviewer.py")

