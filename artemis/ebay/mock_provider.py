import random
from typing import Any, Dict, List
from artemis.core.logger import get_logger

logger = get_logger("ebay_mock")

class EbayMockProvider:
    """High-fidelity eBay Browse API simulator for offline testing or instant local demos."""
    
    LAPTOP_TEMPLATES = [
        {
            "title_tpl": "Lenovo ThinkPad T14 Gen 3 14\" FHD Touch ({ram} RAM, {ssd} SSD) Core i5-1245U",
            "condition": "Certified Refurbished",
            "base_price": 549.00,
            "seller": "think_refurb_direct",
            "feedback": 99.4,
            "reviews": 18240,
            "image": "https://i.ebayimg.com/images/g/p7wAAOSw6eplN7K~/s-l1600.jpg",
        },
        {
            "title_tpl": "Lenovo ThinkPad T14 Gen 3 AMD Ryzen 5 PRO 6650U - {ram} / {ssd} NVMe - Excellent",
            "condition": "Excellent - Refurbished",
            "base_price": 489.00,
            "seller": "certified_pc_depot",
            "feedback": 99.1,
            "reviews": 34120,
            "image": "https://i.ebayimg.com/images/g/c~sAAOSwq15lVwYq/s-l1600.jpg",
        },
        {
            "title_tpl": "Lenovo ThinkPad T14 Gen 3 Laptop Core i7-1260P {ram} RAM {ssd} PCIe 4.0 Win 11 Pro",
            "condition": "Open Box",
            "base_price": 599.00,
            "seller": "pro_enterprise_it",
            "feedback": 98.7,
            "reviews": 8940,
            "image": "https://i.ebayimg.com/images/g/HpkAAOSwo1xl0iPn/s-l1600.jpg",
        },
        {
            "title_tpl": "Lenovo ThinkPad T14 Gen 3 - FOR PARTS OR REPAIR - Broken Screen 8GB RAM No SSD",
            "condition": "For parts or not working",
            "base_price": 149.00,
            "seller": "as_is_salvage",
            "feedback": 91.2,
            "reviews": 320,
            "image": "https://i.ebayimg.com/images/g/Z9kAAOSwvSxl2~1t/s-l1600.jpg",
        },
        {
            "title_tpl": "Lenovo ThinkPad T14 Gen 2 (Older Model) 8GB RAM 256GB SSD Core i5",
            "condition": "Used",
            "base_price": 380.00,
            "seller": "quick_deals_tech",
            "feedback": 96.5,
            "reviews": 2100,
            "image": "https://i.ebayimg.com/images/g/7pYAAOSwS1hl7Y2r/s-l1600.jpg",
        },
    ]
    
    PHONE_TEMPLATES = [
        {
            "title_tpl": "Apple iPhone 13 Pro 128GB Sierra Blue Unlocked - Excellent Condition",
            "condition": "Excellent - Refurbished",
            "base_price": 499.00,
            "seller": "mobile_depot_usa",
            "feedback": 99.2,
            "reviews": 42100,
            "image": "https://i.ebayimg.com/images/g/E8QAAOSwzH9k5f6A/s-l1600.jpg",
        },
        {
            "title_tpl": "Apple iPhone 13 Pro 256GB Graphite Unlocked - 100% Battery Health Clean ESN",
            "condition": "Open Box",
            "base_price": 549.00,
            "seller": "apple_certified_deals",
            "feedback": 99.6,
            "reviews": 15800,
            "image": "https://i.ebayimg.com/images/g/QtkAAOSw1K9k5f6B/s-l1600.jpg",
        },
    ]

    @classmethod
    def generate_candidates(cls, query: str, constraints: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Generates realistic eBay item summaries matching query and constraints."""
        q_lower = query.lower()
        items = []
        
        aspects = constraints.get("aspect_filters", {})
        ram = aspects.get("RAM Size", ["16 GB"])[0] if aspects.get("RAM Size") else "16 GB"
        ssd = aspects.get("SSD Capacity", ["512 GB"])[0] if aspects.get("SSD Capacity") else "512 GB"
        
        templates = cls.PHONE_TEMPLATES if ("iphone" in q_lower or "phone" in q_lower) else cls.LAPTOP_TEMPLATES
        
        for idx, tpl in enumerate(templates):
            item_id = f"v1|{random.randint(110000000000, 399999999999)}|0"
            title = tpl["title_tpl"].format(ram=ram, ssd=ssd)
            price_val = tpl["base_price"]
            
            # Realistic eBay Browse API item summary object
            item_obj = {
                "itemId": item_id,
                "title": title,
                "price": {
                    "value": str(price_val),
                    "currency": constraints.get("currency", "USD"),
                },
                "condition": tpl["condition"],
                "conditionId": "2000" if "Refurbished" in tpl["condition"] else "1000",
                "image": {
                    "imageUrl": tpl["image"],
                },
                "itemWebUrl": f"https://www.ebay.com/itm/{item_id.split('|')[1]}",
                "itemAffiliateWebUrl": f"https://www.ebay.com/itm/{item_id.split('|')[1]}?epid=12345",
                "seller": {
                    "username": tpl["seller"],
                    "feedbackPercentage": str(tpl["feedback"]),
                    "feedbackScore": tpl["reviews"],
                },
                "shippingOptions": [
                    {
                        "shippingCost": {"value": "0.00", "currency": "USD"},
                        "shippingCostType": "FREE",
                    }
                ],
                "buyingOptions": ["FIXED_PRICE"],
                "aspects": {
                    "RAM Size": [ram],
                    "SSD Capacity": [ssd],
                    "Brand": ["Lenovo" if "thinkpad" in q_lower else "Apple"],
                },
            }
            items.append(item_obj)

        p_max = constraints.get("price_max")
        p_min = constraints.get("price_min")
        if p_max is not None:
            filtered = [it for it in items if float(it["price"]["value"]) <= float(p_max)]
            if filtered:
                items = filtered
            elif items:
                items[0]["price"]["value"] = str(float(p_max))
        if p_min is not None:
            filtered = [it for it in items if float(it["price"]["value"]) >= float(p_min)]
            if filtered:
                items = filtered
            elif items:
                items[0]["price"]["value"] = str(float(p_min))
            
        logger.info(f"Mock eBay provider generated {len(items)} candidate listings for query: '{query}'")
        return items
