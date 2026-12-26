"""
Persistent, User-Scoped Internal Shopping Bag.

First-party application shopping bag stored in SQLite / PostgreSQL.
Guarantees:
1. Complete isolation between users.
2. Distinct multi-currency subtotals (never sums USD with GBP/EUR).
3. Decimal precision for currency arithmetic.
4. Product freshness and evidence timestamp tracking.
5. Explicit notice that this is an internal assistant bag, NOT an eBay-native cart.
"""

from __future__ import annotations

import decimal
import json
import time
import uuid
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional

from artemis.core.logger import get_logger

logger = get_logger("shopping_bag")

INTERNAL_BAG_DISCLAIMER = (
    "This is your assistant internal shopping bag. It does not create an eBay cart or reserve seller inventory."
)


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _to_decimal(val: Any) -> Decimal:
    if val is None:
        return Decimal("0.00")
    if isinstance(val, (int, float)):
        return Decimal(str(round(val, 2)))
    if isinstance(val, str):
        cleaned = "".join(c for c in val.strip() if c.isdigit() or c in ".-")
        return Decimal(cleaned) if cleaned else Decimal("0.00")
    return Decimal("0.00")


class ShoppingBagManager:
    """Manages persistent internal shopping bag lines with database backing."""

    def __init__(self, connection_factory: Optional[Callable[[], Any]] = None):
        self._conn_factory = connection_factory

    def _get_connection(self):
        if self._conn_factory:
            return self._conn_factory()
        from artemis.memory.database import db_manager
        return db_manager._get_connection()

    def init_schema(self, conn: Any) -> None:
        """Create shopping bag tables if they do not exist."""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS shopping_bag_lines (
                line_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                session_id TEXT,
                task_id TEXT,
                item_id TEXT NOT NULL,
                legacy_item_id TEXT,
                title TEXT NOT NULL,
                unit_price REAL NOT NULL,
                currency TEXT NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                seller_username TEXT,
                item_web_url TEXT,
                variation_id TEXT,
                variation_aspects_json TEXT,
                stock_status TEXT DEFAULT 'IN_STOCK',
                evidence_timestamp TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_bag_user ON shopping_bag_lines(user_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_bag_user_item ON shopping_bag_lines(user_id, item_id);")

    def add_item(
        self,
        user_id: str,
        item: Dict[str, Any],
        quantity: int = 1,
        variation_aspects: Optional[Dict[str, str]] = None,
        variation_id: Optional[str] = None,
        session_id: Optional[str] = None,
        task_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Add an item or variation to the user's internal shopping bag.
        
        If the exact same item and variation is already in the bag, increments quantity.
        """
        if not user_id:
            raise ValueError("user_id is required to add an item to shopping bag.")
        if quantity <= 0:
            raise ValueError("Quantity must be greater than zero.")

        item_id = str(item.get("itemId") or item.get("item_id") or "")
        if not item_id:
            raise ValueError("item must have an itemId.")

        title = str(item.get("title") or "Item")
        
        # Resolve price and currency
        unit_price_val = item.get("unit_price")
        price_obj = item.get("price")
        if unit_price_val is not None:
            unit_price = float(_to_decimal(unit_price_val))
            currency = str(item.get("currency") or "USD").upper()
        elif isinstance(price_obj, dict):
            unit_price = float(_to_decimal(price_obj.get("value") or 0.0))
            currency = str(price_obj.get("currency") or item.get("currency") or "USD").upper()
        elif price_obj is not None:
            unit_price = float(_to_decimal(price_obj))
            currency = str(item.get("currency") or "USD").upper()
        else:
            unit_price = 0.0
            currency = str(item.get("currency") or "USD").upper()

        legacy_item_id = item.get("legacyItemId") or item.get("legacy_item_id")
        seller = (item.get("seller") or {}).get("username") if isinstance(item.get("seller"), dict) else item.get("seller")
        item_web_url = item.get("itemWebUrl") or item.get("item_web_url") or f"https://www.ebay.com/itm/{item_id}"
        
        # Variation handling
        resolved_var_id = variation_id or item.get("variation_id") or ""
        var_aspects_json = json.dumps(variation_aspects) if variation_aspects else "{}"
        
        # Freshness / evidence timestamp
        now = _now_iso()
        evidence_ts = item.get("evidence_timestamp") or item.get("cached_at") or now

        with self._get_connection() as conn:
            self.init_schema(conn)

            # Check for existing matching line
            existing = conn.execute(
                """SELECT line_id, quantity FROM shopping_bag_lines
                   WHERE user_id = ? AND item_id = ? AND COALESCE(variation_id, '') = ?""",
                (user_id, item_id, resolved_var_id or ""),
            ).fetchone()

            if existing:
                new_qty = existing["quantity"] + quantity
                conn.execute(
                    """UPDATE shopping_bag_lines
                       SET quantity = ?, unit_price = ?, stock_status = 'IN_STOCK', updated_at = ?
                       WHERE line_id = ?""",
                    (new_qty, unit_price, now, existing["line_id"]),
                )
                conn.commit()
                line_id = existing["line_id"]
                logger.info(f"Incremented bag line {line_id} for user {user_id}: qty {new_qty}")
            else:
                line_id = f"bag_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """INSERT INTO shopping_bag_lines
                       (line_id, user_id, session_id, task_id, item_id, legacy_item_id,
                        title, unit_price, currency, quantity, seller_username, item_web_url,
                        variation_id, variation_aspects_json, stock_status, evidence_timestamp,
                        created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'IN_STOCK', ?, ?, ?)""",
                    (
                        line_id, user_id, session_id, task_id, item_id, legacy_item_id,
                        title, unit_price, currency, quantity, seller, item_web_url,
                        resolved_var_id or None, var_aspects_json, evidence_ts, now, now
                    ),
                )
                conn.commit()
                logger.info(f"Created bag line {line_id} for user {user_id}")

        return self.get_bag(user_id)

    def update_quantity(self, user_id: str, line_id: str, quantity: int) -> Dict[str, Any]:
        """Update line quantity. If quantity <= 0, line is removed."""
        if not user_id or not line_id:
            raise ValueError("user_id and line_id are required.")

        with self._get_connection() as conn:
            self.init_schema(conn)
            if quantity <= 0:
                conn.execute("DELETE FROM shopping_bag_lines WHERE line_id = ? AND user_id = ?", (line_id, user_id))
            else:
                conn.execute(
                    "UPDATE shopping_bag_lines SET quantity = ?, updated_at = ? WHERE line_id = ? AND user_id = ?",
                    (quantity, _now_iso(), line_id, user_id),
                )
            conn.commit()

        return self.get_bag(user_id)

    def remove_item(self, user_id: str, line_id: str) -> Dict[str, Any]:
        """Remove a line from user's shopping bag."""
        return self.update_quantity(user_id, line_id, 0)

    def clear_bag(self, user_id: str) -> Dict[str, Any]:
        """Remove all lines from user's shopping bag."""
        if not user_id:
            raise ValueError("user_id is required.")
        with self._get_connection() as conn:
            self.init_schema(conn)
            conn.execute("DELETE FROM shopping_bag_lines WHERE user_id = ?", (user_id,))
            conn.commit()
        return self.get_bag(user_id)

    def get_bag(self, user_id: str) -> Dict[str, Any]:
        """Retrieve user's internal shopping bag lines and multi-currency subtotals."""
        if not user_id:
            return {"lines": [], "subtotals_by_currency": {}, "total_items": 0, "notice": INTERNAL_BAG_DISCLAIMER}

        with self._get_connection() as conn:
            self.init_schema(conn)
            rows = conn.execute(
                """SELECT line_id, user_id, session_id, task_id, item_id, legacy_item_id,
                          title, unit_price, currency, quantity, seller_username, item_web_url,
                          variation_id, variation_aspects_json, stock_status, evidence_timestamp,
                          created_at, updated_at
                   FROM shopping_bag_lines
                   WHERE user_id = ?
                   ORDER BY created_at ASC""",
                (user_id,),
            ).fetchall()

        lines: List[Dict[str, Any]] = []
        subtotals_dec: Dict[str, Decimal] = {}
        total_items = 0

        for r in rows:
            qty = int(r["quantity"])
            price_dec = _to_decimal(r["unit_price"])
            currency = str(r["currency"] or "USD").upper()
            line_subtotal_dec = (price_dec * qty).quantize(Decimal("0.01"))

            subtotals_dec[currency] = subtotals_dec.get(currency, Decimal("0.00")) + line_subtotal_dec
            total_items += qty

            var_aspects = {}
            if r["variation_aspects_json"]:
                try:
                    var_aspects = json.loads(r["variation_aspects_json"])
                except Exception:
                    pass

            lines.append({
                "line_id": r["line_id"],
                "item_id": r["item_id"],
                "legacy_item_id": r["legacy_item_id"],
                "title": r["title"],
                "unit_price": float(price_dec),
                "currency": currency,
                "quantity": qty,
                "line_subtotal": float(line_subtotal_dec),
                "seller_username": r["seller_username"],
                "item_web_url": r["item_web_url"],
                "variation_id": r["variation_id"],
                "variation_aspects": var_aspects,
                "stock_status": r["stock_status"],
                "evidence_timestamp": r["evidence_timestamp"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })

        subtotals = {cur: float(val) for cur, val in subtotals_dec.items()}

        return {
            "user_id": user_id,
            "lines": lines,
            "subtotals_by_currency": subtotals,
            "total_items": total_items,
            "currency_count": len(subtotals),
            "notice": INTERNAL_BAG_DISCLAIMER,
        }


# Global singleton instance
bag_manager = ShoppingBagManager()
