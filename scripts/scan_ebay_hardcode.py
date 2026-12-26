import os
import re

files = [f for f in sorted(os.listdir("backend/ebay")) if f.endswith(".py") and f != "__init__.py"]

patterns = {
    "currency": re.compile(r"(\$|\bUSD\b|\bdollars?\b|\bbucks?\b)", re.I),
    "product_noun": re.compile(r"\b(laptop|phone|iphone|macbook|ipad|shoes?|sneakers?|boots?|camera|guitar|chair|sofa|table|window|bike|bicycle|drill|mower|dress|shirt|pants|textbook|book)\b", re.I),
    "brand_name": re.compile(r"\b(apple|nike|samsung|sony|dell|hp|lenovo|asus|acer|dyson|bose|adidas|puma|reebok|gucci|prada)\b", re.I),
    "category_ids": re.compile(r"\b(?:categoryId|category_id|category_ids)\b\s*[:=]\s*[\"\'\d]+", re.I),
}

for fname in files:
    fpath = os.path.join("backend/ebay", fname)
    with open(fpath, "r", encoding="utf-8") as f:
        lines = f.readlines()
    matches_found = []
    for idx, line in enumerate(lines, 1):
        for pkey, pat in patterns.items():
            m = pat.findall(line)
            if m:
                # filter out obvious comment/docstring lines unless critical
                clean_l = line.strip()
                matches_found.append((idx, pkey, m, clean_l))
    print(f"=== File: {fname} ({len(lines)} lines, {len(matches_found)} potential matches) ===")
    for idx, pkey, m, clean_l in matches_found[:25]:
        print(f"  L{idx:4d} [{pkey:12s}] {list(set(m))[:4]}: {clean_l[:90]}")
    if len(matches_found) > 25:
        print(f"  ... and {len(matches_found) - 25} more matches")
