"""Active Visible Batch Memory & Multi-Key Entity Matcher (Phase 1).

Provides multi-dimensional indexing (ordinals, prices, distinct token n-grams,
colors, condition) over displayed catalog items so user references like:
- "The Space Grey one"
- "Take the $79 option"
- "Open the first one"
- "Select MX Master"
resolve to the exact item without restarting search or triggering topic shifts.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple


ORDINAL_MAP = {
    "first": 0, "1st": 0, "1": 0, "top": 0, "top one": 0, "first one": 0,
    "second": 1, "2nd": 1, "2": 1, "second one": 1,
    "third": 2, "3rd": 2, "3": 2, "third one": 2,
    "fourth": 3, "4th": 3, "4": 3, "fourth one": 3,
    "fifth": 4, "5th": 4, "5": 4, "fifth one": 4,
    "sixth": 5, "6th": 5, "6": 5,
    "seventh": 6, "7th": 6, "7": 6,
    "eighth": 7, "8th": 7, "8": 7,
    "ninth": 8, "9th": 8, "9": 8,
    "tenth": 9, "10th": 9, "10": 9,
}

FILLER_WORDS = {
    "i", "want", "would", "like", "to", "buy", "open", "view", "show", "select",
    "choose", "pick", "take", "get", "the", "a", "an", "one", "item", "option",
    "deal", "listing", "product", "please", "this", "that", "it", "can", "you",
    "me", "now", "on", "my", "screen", "go", "ahead", "with", "check",
    "look", "at", "see", "bring", "up", "give"
}

ACTION_TRIGGERS = {
    "cart": re.compile(r"\b(?:add|put)\b.*\b(?:cart|basket)\b|\b(?:add(?:\s+to)?\s+cart|cart\s+it|view\s+cart)\b", re.I),
    "buy": re.compile(r"\b(?:buy|purchase|checkout)\b", re.I),
    "open": re.compile(r"\b(?:open|show|view|inspect|display|check(?:\s+out)?)\b", re.I),
    "details": re.compile(r"\b(?:tell\s+me\s+more|more\s+details?|specs?|specifications?)\b", re.I),
}


def _clean_price(raw: Any) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, dict):
        raw = raw.get("value") or raw.get("price") or ""
    text = str(raw or "").replace(",", "").strip()
    match = re.search(r"(\d+(?:\.\d+)?)", text)
    if match:
        try:
            return float(match.group(1))
        except (ValueError, TypeError):
            return float("inf")
    return float("inf")


class VisibleBatchItem:
    """Indexed metadata for a single displayed item in the active visible batch."""

    def __init__(self, position: int, raw_item: Dict[str, Any]):
        self.position = position  # 0-indexed
        self.raw = dict(raw_item)
        self.item_id = str(raw_item.get("itemId") or raw_item.get("item_id") or "")
        self.title = str(raw_item.get("title") or "")
        self.url = str(raw_item.get("itemWebUrl") or raw_item.get("itemAffiliateWebUrl") or "")
        self.price = _clean_price(raw_item.get("price"))
        self.condition = str(raw_item.get("condition") or "")

        # Extract normalized tokens and distinctive n-grams
        self._build_indices()

    def _build_indices(self) -> None:
        clean_title = unicodedata.normalize("NFKC", self.title).casefold()
        self.title_words = [w for w in re.findall(r"[\w\d]+", clean_title) if len(w) > 1]
        self.distinct_tokens = set(self.title_words) - FILLER_WORDS

        # Add price tokens (e.g. 79.99 -> "79", "79.99", "80")
        self.price_tokens = set()
        if self.price != float("inf"):
            p_int = int(round(self.price))
            self.price_tokens.add(f"{self.price:.2f}")
            self.price_tokens.add(f"{self.price:.0f}")
            self.price_tokens.add(str(p_int))
            for sym in ("$", "£", "€", "¥", "₹", "₩", "CAD", "AUD"):
                self.price_tokens.add(f"{sym}{p_int}")

        # Extract bigrams from title (e.g. "space grey", "mx master", "master 3s")
        self.bigrams = set()
        if len(self.title_words) >= 2:
            for i in range(len(self.title_words) - 1):
                self.bigrams.add(f"{self.title_words[i]} {self.title_words[i+1]}")
        
        # Extract trigrams
        self.trigrams = set()
        if len(self.title_words) >= 3:
            for i in range(len(self.title_words) - 2):
                self.trigrams.add(f"{self.title_words[i]} {self.title_words[i+1]} {self.title_words[i+2]}")

        # Aspect tokens if localizedAspects present
        self.aspect_tokens = set()
        for asp in self.raw.get("localizedAspects", []):
            val = str(asp.get("value") or "").casefold()
            for w in re.findall(r"[\w\d]+", val):
                if len(w) > 1 and w not in FILLER_WORDS:
                    self.aspect_tokens.add(w)


class VisibleBatchManager:
    """Manages the active visible screen candidates, providing instant disambiguation."""

    def __init__(self, items: Optional[List[Dict[str, Any]]] = None, batch_id: Optional[str] = None):
        self.batch_id = batch_id or ""
        self.items: List[VisibleBatchItem] = []
        if items:
            for idx, it in enumerate(items):
                if isinstance(it, dict):
                    self.items.append(VisibleBatchItem(idx, it))

    def __len__(self) -> int:
        return len(self.items)

    @classmethod
    def from_state(cls, state: Dict[str, Any], principal_user_id: Optional[str] = None) -> "VisibleBatchManager":
        if principal_user_id and state.get("user_id") and state.get("user_id") != principal_user_id:
            raise PermissionError("VISIBLE_BATCH_OWNER_MISMATCH")
        # Enforce that items strictly come from the verified displayed batch
        items = (
            state.get("displayed_items")
            or (state.get("candidates") if state.get("batch_displayed") or state.get("has_displayed") else None)
            or []
        )
        return cls(items, batch_id=state.get("display_batch_id"))

    def resolve(self, query: str) -> Dict[str, Any]:
        """
        Resolves an utterance against the active items in the batch.
        Returns:
            {
                "status": "resolved" | "ambiguous" | "unresolved",
                "item": Dict (raw item if resolved),
                "candidates": List[Dict] (if ambiguous),
                "match_type": str,
                "action_hint": str ("add_to_cart" | "buy_now" | "open_item" | "details" | "select"),
                "reason": str
            }
        """
        if not self.items:
            return {"status": "unresolved", "reason": "empty_batch"}

        q_clean = unicodedata.normalize("NFKC", (query or "")).casefold().strip()
        q_clean = re.sub(r"\bon\s+(?:my\s+|the\s+)?(?:phone|device|screen)\b", " ", q_clean)

        # Determine action intent in utterance
        action_hint = "select"
        if ACTION_TRIGGERS["cart"].search(q_clean):
            action_hint = "add_to_cart"
        elif ACTION_TRIGGERS["buy"].search(q_clean):
            action_hint = "buy_now"
        elif ACTION_TRIGGERS["details"].search(q_clean):
            action_hint = "details"
        elif ACTION_TRIGGERS["open"].search(q_clean):
            action_hint = "open_item"

        # 1. Exact Listing Identity (itemId or full url)
        for b_item in self.items:
            if b_item.item_id and b_item.item_id in q_clean:
                return {
                    "status": "resolved",
                    "item": b_item.raw,
                    "match_type": "listing_id",
                    "action_hint": action_hint,
                }
            if b_item.url and b_item.url in q_clean:
                return {
                    "status": "resolved",
                    "item": b_item.raw,
                    "match_type": "item_url",
                    "action_hint": action_hint,
                }

        # 2. Ordinal Matching ("first one", "option 2", "#1", "top result", "last one")
        if re.search(r"\b(?:last(?:\s+one)?)\b", q_clean):
            return {
                "status": "resolved",
                "item": self.items[-1].raw,
                "match_type": "ordinal_last",
                "action_hint": action_hint,
            }

        # Match specific patterns like "option 1", "item #2", "result 3"
        opt_match = re.search(r"\b(?:item|option|result|number|#)\s*#?(\d+)\b", q_clean)
        if opt_match:
            try:
                idx = int(opt_match.group(1)) - 1
                if 0 <= idx < len(self.items):
                    return {
                        "status": "resolved",
                        "item": self.items[idx].raw,
                        "match_type": "ordinal_number",
                        "action_hint": action_hint,
                    }
            except (ValueError, TypeError):
                pass

        for word, idx in ORDINAL_MAP.items():
            if re.search(r"\b" + re.escape(word) + r"\b", q_clean):
                if 0 <= idx < len(self.items):
                    return {
                        "status": "resolved",
                        "item": self.items[idx].raw,
                        "match_type": "ordinal_word",
                        "action_hint": action_hint,
                    }

        # 3. Comparative Price Matching ("cheapest", "most expensive", "lowest price")
        if re.search(r"\b(?:cheapest|lowest(?:\s+price)?|most\s+affordable|budget(?:\s+one)?)\b", q_clean):
            sorted_by_price = sorted(self.items, key=lambda x: x.price)
            if sorted_by_price and sorted_by_price[0].price != float("inf"):
                return {
                    "status": "resolved",
                    "item": sorted_by_price[0].raw,
                    "match_type": "price_cheapest",
                    "action_hint": action_hint,
                }

        if re.search(r"\b(?:most\s+expensive|priciest|highest(?:\s+price)?)\b", q_clean):
            valid_price = [it for it in self.items if it.price != float("inf")]
            if valid_price:
                sorted_high = sorted(valid_price, key=lambda x: x.price, reverse=True)
                return {
                    "status": "resolved",
                    "item": sorted_high[0].raw,
                    "match_type": "price_priciest",
                    "action_hint": action_hint,
                }

        # Exact Price Matching ("the $79 one", "79.99 option", "under $80", "£50 option")
        price_num_match = re.search(r"[$£€¥₹₩₽₪₫]?\s*(\d+(?:\.\d+)?)\s*(?:dollars?|bucks|pounds?|euros?|rupees?|yen|won|cents?|[$£€¥₹₩₽₪₫])?", q_clean)
        if price_num_match:
            cand_p = price_num_match.group(1)
            matched_price_items = []
            for b_item in self.items:
                if cand_p in b_item.price_tokens:
                    matched_price_items.append(b_item)
                elif abs(b_item.price - float(cand_p)) < 1.0:
                    matched_price_items.append(b_item)
            if len(matched_price_items) == 1:
                return {
                    "status": "resolved",
                    "item": matched_price_items[0].raw,
                    "match_type": "exact_price",
                    "action_hint": action_hint,
                }
            elif len(matched_price_items) > 1:
                return {
                    "status": "ambiguous",
                    "candidates": [it.raw for it in matched_price_items],
                    "match_type": "exact_price",
                    "action_hint": action_hint,
                }

        # 4. Multi-token & N-gram matching (e.g. "Space Grey", "MX Master", "Razer", "Anywhere")
        # Strip all action and filler words
        tokens = [w for w in re.findall(r"[\w\d]+", q_clean) if len(w) > 1 and w not in FILLER_WORDS]
        if not tokens:
            return {"status": "unresolved", "reason": "no_salient_tokens"}

        full_token_str = " ".join(tokens)

        # Check Trigram or Bigram exact hits in title
        ngram_matches = []
        for b_item in self.items:
            t_low = b_item.title.casefold()
            if full_token_str in t_low:
                ngram_matches.append(b_item)
            elif any(bg in full_token_str for bg in b_item.bigrams):
                ngram_matches.append(b_item)

        if len(ngram_matches) == 1:
            return {
                "status": "resolved",
                "item": ngram_matches[0].raw,
                "match_type": "title_ngram",
                "action_hint": action_hint,
            }
        elif len(ngram_matches) > 1:
            return {
                "status": "ambiguous",
                "candidates": [it.raw for it in ngram_matches],
                "match_type": "title_ngram",
                "action_hint": action_hint,
            }

        # Check individual token overlap
        scored: List[Tuple[float, VisibleBatchItem]] = []
        for b_item in self.items:
            match_count = 0
            for t in tokens:
                if t in b_item.distinct_tokens or any(t in tok for tok in b_item.distinct_tokens):
                    match_count += 1
                elif t in b_item.aspect_tokens:
                    match_count += 0.8
            score = match_count / len(tokens) if tokens else 0
            if score >= 0.5:
                scored.append((score, b_item))

        scored.sort(key=lambda x: x[0], reverse=True)

        if scored:
            best_score = scored[0][0]
            top_matches = [it for s, it in scored if s == best_score]
            if len(top_matches) == 1 and best_score >= 0.6:
                return {
                    "status": "resolved",
                    "item": top_matches[0].raw,
                    "match_type": "token_score",
                    "action_hint": action_hint,
                }
            elif len(top_matches) > 1 and best_score >= 0.6:
                return {
                    "status": "ambiguous",
                    "candidates": [it.raw for it in top_matches],
                    "match_type": "token_score",
                    "action_hint": action_hint,
                }

        return {"status": "unresolved", "reason": "no_candidate_matched"}
