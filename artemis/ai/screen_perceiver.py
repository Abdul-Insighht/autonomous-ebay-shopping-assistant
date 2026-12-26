import base64
import json
import re
from typing import Any, Dict, List, Optional
import httpx
from artemis.core.config import settings
from artemis.core.logger import get_logger

logger = get_logger("screen_perceiver")

class ScreenPerceiver:
    """Mobile-First Visual Perception Engine.
    Directly extracts visible items, exact prices, conditions, and tap coordinates
    from the physical phone's live screenshot so that speech and actions are 100% grounded in reality.
    """

    PROMPT = """Analyze this mobile screen from the eBay app.
It may be an eBay search results list OR an individual product listing details screen.
Extract the products visible on the screen:
- If this is a search results screen: return the items in order from top to bottom (index 1, 2, 3...)
- If this is a single product listing/item details screen: return the single product being viewed as index 1.

For each product, return:
- index: 1-based integer (1, 2, 3...)
- title: actual descriptive product name ONLY (e.g. 'Dell Latitude 5520 15.6" Touchscreen Laptop', '3-Piece XTRAMAN Pop-Up Defenders', 'Hot Wheels 2024 Diecast Car'). CRITICAL: NEVER return condition badges ('Brand New', 'Pre-Owned', 'Excellent - Refurbished', 'Open Box'), buying formats ('or Best Offer', 'Buy It Now'), shipping text ('Free shipping', 'Located in...'), or price ranges ('$549.99 - $624.99') as title! If a card displays a badge above or below the title, extract the real product text as 'title' and put the badge in 'condition'.
- price: price as displayed (e.g. '$152.00', '$179.95')
- condition: condition tag if visible (e.g. 'Certified - Refurbished', 'Open Box', 'Pre-Owned', 'New', 'Refurbished')
- rating: star rating / review count if visible (e.g. '4.5 (154)')
- shipping: shipping cost if visible (e.g. '+$38.94 delivery' or 'Free shipping')
- tap_coordinate_pct: [x_pct, y_pct] center of this item card or primary item in percentage (0 to 100) from top-left

Respond ONLY with a valid JSON array of objects:
[
  {
    "index": 1,
    "title": "Sony WH-1000XM5 Wireless Noise Canceling Headphones Black",
    "price": "$179.95",
    "condition": "New Sealed",
    "rating": "4.8 (154)",
    "shipping": "Free shipping",
    "tap_coordinate_pct": [50, 45]
  }
]"""

    @classmethod
    async def perceive(cls, screenshot_b64: str, screen_width: int = 720, screen_height: int = 1452) -> List[Dict[str, Any]]:
        """Extracts products directly from the phone screenshot using Gemini Vision."""
        if not screenshot_b64 or not settings.GEMINI_API_KEY:
            return []

        # Strip data URI prefix if present
        if "," in screenshot_b64:
            screenshot_b64 = screenshot_b64.split(",", 1)[1]

        # Fast downscale and JPEG compression (~25KB) so upload takes <200ms
        mime_type = "image/png"
        try:
            from PIL import Image
            import io
            img_data = base64.b64decode(screenshot_b64)
            img = Image.open(io.BytesIO(img_data))
            if img.width > 600:
                scale = 600.0 / img.width
                new_h = int(img.height * scale)
                img = img.resize((600, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=80)
            screenshot_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
            mime_type = "image/jpeg"
        except Exception:
            pass

        models_to_try = [settings.GEMINI_LITE_MODEL, settings.GEMINI_CORE_MODEL]
        
        for model in models_to_try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={settings.GEMINI_API_KEY}"
            payload = {
                "contents": [
                    {
                        "parts": [
                            {"text": cls.PROMPT},
                            {"inlineData": {"mimeType": mime_type, "data": screenshot_b64}}
                        ]
                    }
                ],
                "generationConfig": {
                    "temperature": 0.1,
                    "responseMimeType": "application/json",
                }
            }

            try:
                async with httpx.AsyncClient(timeout=3.5) as client:
                    resp = await client.post(url, json=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                        items = json.loads(text)
                        
                        valid_items = []
                        # Convert percentage / per-mille / pixel coordinates to physical pixel taps
                        for it in items:
                            t_val = str(it.get("title") or "").strip()
                            BADGE_STRINGS = {
                                "brand new", "new", "pre-owned", "preowned", "used", "refurbished", "open box",
                                "excellent - refurbished", "very good - refurbished", "good - refurbished",
                                "certified refurbished", "seller refurbished", "for parts or not working", "parts only",
                                "or best offer", "best offer", "buy it now", "sponsored", "free shipping", "free returns",
                                "new low price", "top rated plus", "top rated", "verified"
                            }
                            is_badge_title = (t_val.lower() in BADGE_STRINGS) or any(t_val.lower() == b for b in BADGE_STRINGS) or bool(re.search(r"^\$\d+.*-\s*\$\d+", t_val))
                            if not t_val or t_val.lower() in ("null", "none", "verified ebay listing") or is_badge_title:
                                brand = it.get("brand") or ""
                                model_name = it.get("model") or ""
                                t_val = f"{brand} {model_name}".strip()
                            if not t_val or (t_val.lower() in BADGE_STRINGS) or bool(re.search(r"^\$\d+.*-\s*\$\d+", t_val)):
                                continue
                            it["title"] = t_val

                            p_raw = str(it.get("price") or "").strip()
                            if p_raw in ("$0.00", "0.00", "$0", "0"):
                                continue

                            coord = it.get("tap_coordinate_pct", [50, 45])
                            raw_x = float(coord[0]) if len(coord) > 0 else 50.0
                            raw_y = float(coord[1]) if len(coord) > 1 else 45.0
                            
                            # Normalize X
                            if raw_x <= 1.0:
                                it["tap_x"] = int(raw_x * screen_width)
                            elif raw_x <= 100.0:
                                it["tap_x"] = int((raw_x / 100.0) * screen_width)
                            elif raw_x <= 1000.0:
                                it["tap_x"] = int((raw_x / 1000.0) * screen_width)
                            else:
                                it["tap_x"] = int(raw_x)

                            # Normalize Y
                            if raw_y <= 1.0:
                                it["tap_y"] = int(raw_y * screen_height)
                            elif raw_y <= 100.0:
                                it["tap_y"] = int((raw_y / 100.0) * screen_height)
                            elif raw_y <= 1000.0:
                                it["tap_y"] = int((raw_y / 1000.0) * screen_height)
                            else:
                                it["tap_y"] = int(raw_y)
                            
                            valid_items.append(it)
                            
                        logger.info(f"👁️ ScreenPerceiver identified {len(valid_items)} real products on phone screen using {model}!")
                        return valid_items
                    else:
                        logger.warning(f"Screen perception ({model}) HTTP {resp.status_code}: {resp.text[:120]}")
            except Exception as e:
                logger.warning(f"Screen perception exception with {model}: {repr(e)}")

        return []

    @classmethod
    def generate_grounded_speech(cls, items: List[Dict[str, Any]], query: str = "") -> str:
        """Generates consultative personal shopper speech grounded in visible or candidate listings."""
        clean_q = query.replace("Only show", "").replace("only show", "").strip() or query
        if not items:
            return f"I've searched for {clean_q} on your screen. Take a look and let me know if any model catches your eye, or say 'open the first one'."

        it1 = items[0]
        title1 = it1.get("title", "first item")
        price1_val = it1.get("price")
        if isinstance(price1_val, dict):
            price1 = f"${float(price1_val.get('value', '0.00')):.2f}"
        else:
            price1 = str(price1_val) if price1_val else ""
            
        cond1 = it1.get("condition")
        if isinstance(cond1, dict):
            cond1 = cond1.get("conditionDisplayName", "")
        cond_str1 = f"in {cond1} condition" if cond1 else ""

        title1_clean = re.sub(r"[^\w\s-]", "", title1)
        short_title1 = " ".join(title1_clean.split()[:5]) if title1_clean else "first item"

        seller1 = it1.get("seller", {})
        seller_name = seller1.get("username", "") if isinstance(seller1, dict) else ""
        seller_str = f" from {seller_name}" if seller_name else ""

        if len(items) >= 2:
            it2 = items[1]
            title2 = it2.get("title", "second item")
            price2_val = it2.get("price")
            if isinstance(price2_val, dict):
                price2 = f"${float(price2_val.get('value', '0.00')):.2f}"
            else:
                price2 = str(price2_val) if price2_val else ""
            cond2 = it2.get("condition")
            if isinstance(cond2, dict):
                cond2 = cond2.get("conditionDisplayName", "")
            cond_str2 = f"({cond2})" if cond2 else ""

            title2_clean = re.sub(r"[^\w\s-]", "", title2)
            short_title2 = " ".join(title2_clean.split()[:5]) if title2_clean else "second option"

            return (
                f"I found standout verified deals on your screen for {clean_q}! "
                f"The top pick is the {short_title1} for {price1} {cond_str1}{seller_str}. "
                f"Second option is the {short_title2} for {price2} {cond_str2}. "
                f"Would you like me to open the first one, or the second one?"
            )
        else:
            return (
                f"Here is the top verified recommendation for {clean_q} on your screen: "
                f"the {short_title1} for {price1} {cond_str1}{seller_str}. "
                f"Take a look—would you like to open it, add it to your cart, or buy it now?"
            )

screen_perceiver = ScreenPerceiver()
