"""Storage behind a small interface.

Phase 1 uses SQLite. Moving to DynamoDB, Cosmos DB or Firestore later means writing one new
class that implements `Storage`; nothing else changes.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from core.listing import Listing
from core.orders import Order, OrderData
from core.pricing import PriceBreakdown
from core.products import Product, SavedProduct
from core.profile import SellerProfile

DEFAULT_USER = "default"


class SavedListing(BaseModel):
    id: int
    created_at: str
    listing: Listing
    price: PriceBreakdown
    notes: str = ""


class Storage(Protocol):
    def get_profile(self, user_id: str = DEFAULT_USER) -> SellerProfile | None: ...

    def save_profile(self, profile: SellerProfile, user_id: str = DEFAULT_USER) -> None: ...

    def save_listing(
        self,
        listing: Listing,
        price: PriceBreakdown,
        notes: str = "",
        user_id: str = DEFAULT_USER,
    ) -> int: ...

    def list_listings(self, user_id: str = DEFAULT_USER, limit: int = 50) -> list[SavedListing]: ...

    def get_listing(self, listing_id: int, user_id: str = DEFAULT_USER) -> SavedListing | None: ...

    def update_listing(
        self, listing_id: int, listing: Listing, user_id: str = DEFAULT_USER
    ) -> SavedListing | None: ...

    def delete_listing(self, listing_id: int, user_id: str = DEFAULT_USER) -> bool: ...

    def add_order(self, data: OrderData, user_id: str = DEFAULT_USER) -> Order: ...

    def list_orders(self, user_id: str = DEFAULT_USER, limit: int = 500) -> list[Order]: ...

    def get_order(self, order_id: int, user_id: str = DEFAULT_USER) -> Order | None: ...

    def update_order(
        self, order_id: int, data: OrderData, user_id: str = DEFAULT_USER
    ) -> Order | None: ...

    def delete_order(self, order_id: int, user_id: str = DEFAULT_USER) -> bool: ...

    def list_products(self, user_id: str = DEFAULT_USER) -> list[SavedProduct]: ...

    def save_product(self, product: Product, user_id: str = DEFAULT_USER) -> SavedProduct: ...

    def delete_product(self, product_id: int, user_id: str = DEFAULT_USER) -> bool: ...


class SQLiteStorage:
    """One short-lived connection per operation, so it is safe with FastAPI's thread pool."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        with closing(self._connect()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS profiles (
                    user_id TEXT PRIMARY KEY,
                    data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS listings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    listing TEXT NOT NULL,
                    price TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_listings_user ON listings (user_id, id DESC);
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_orders_user ON orders (user_id, id DESC);
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    name_key TEXT NOT NULL,
                    data TEXT NOT NULL,
                    UNIQUE (user_id, name_key)
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def get_profile(self, user_id: str = DEFAULT_USER) -> SellerProfile | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT data FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
        return SellerProfile.model_validate_json(row[0]) if row else None

    def save_profile(self, profile: SellerProfile, user_id: str = DEFAULT_USER) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO profiles (user_id, data) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET data = excluded.data",
                (user_id, profile.model_dump_json()),
            )

    def save_listing(
        self,
        listing: Listing,
        price: PriceBreakdown,
        notes: str = "",
        user_id: str = DEFAULT_USER,
    ) -> int:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "INSERT INTO listings (user_id, created_at, listing, price, notes) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    user_id,
                    datetime.now(UTC).isoformat(),
                    listing.model_dump_json(),
                    price.model_dump_json(),
                    notes,
                ),
            )
            return int(cur.lastrowid)

    def list_listings(self, user_id: str = DEFAULT_USER, limit: int = 50) -> list[SavedListing]:
        limit = max(1, min(limit, 200))
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, created_at, listing, price, notes FROM listings "
                "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [self._to_saved(r) for r in rows]

    @staticmethod
    def _to_saved(row) -> SavedListing:
        return SavedListing(
            id=row[0],
            created_at=row[1],
            listing=json.loads(row[2]),
            price=json.loads(row[3]),
            notes=row[4],
        )

    def get_listing(self, listing_id: int, user_id: str = DEFAULT_USER) -> SavedListing | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT id, created_at, listing, price, notes FROM listings "
                "WHERE id = ? AND user_id = ?",
                (listing_id, user_id),
            ).fetchone()
        return self._to_saved(row) if row else None

    def update_listing(
        self, listing_id: int, listing: Listing, user_id: str = DEFAULT_USER
    ) -> SavedListing | None:
        """Replace the text of a saved listing. The price and notes stay as they were."""
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "UPDATE listings SET listing = ? WHERE id = ? AND user_id = ?",
                (listing.model_dump_json(), listing_id, user_id),
            )
        return self.get_listing(listing_id, user_id) if cur.rowcount else None

    def delete_listing(self, listing_id: int, user_id: str = DEFAULT_USER) -> bool:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM listings WHERE id = ? AND user_id = ?", (listing_id, user_id)
            )
        return cur.rowcount > 0

    # ---- orders: stored as one JSON document each, so a document database fits just as well ----

    @staticmethod
    def _to_order(row) -> Order:
        return Order(id=row[0], created_at=row[1], **json.loads(row[2]))

    def add_order(self, data: OrderData, user_id: str = DEFAULT_USER) -> Order:
        created = datetime.now(UTC).isoformat()
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "INSERT INTO orders (user_id, created_at, data) VALUES (?, ?, ?)",
                (user_id, created, data.model_dump_json()),
            )
            order_id = int(cur.lastrowid)
        return Order(id=order_id, created_at=created, **data.model_dump())

    def list_orders(self, user_id: str = DEFAULT_USER, limit: int = 500) -> list[Order]:
        limit = max(1, min(limit, 1000))
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, created_at, data FROM orders "
                "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [self._to_order(r) for r in rows]

    def get_order(self, order_id: int, user_id: str = DEFAULT_USER) -> Order | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT id, created_at, data FROM orders WHERE id = ? AND user_id = ?",
                (order_id, user_id),
            ).fetchone()
        return self._to_order(row) if row else None

    def update_order(
        self, order_id: int, data: OrderData, user_id: str = DEFAULT_USER
    ) -> Order | None:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "UPDATE orders SET data = ? WHERE id = ? AND user_id = ?",
                (data.model_dump_json(), order_id, user_id),
            )
        return self.get_order(order_id, user_id) if cur.rowcount else None

    def delete_order(self, order_id: int, user_id: str = DEFAULT_USER) -> bool:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM orders WHERE id = ? AND user_id = ?", (order_id, user_id)
            )
        return cur.rowcount > 0

    def list_products(self, user_id: str = DEFAULT_USER) -> list[SavedProduct]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, data FROM products WHERE user_id = ? ORDER BY name_key", (user_id,)
            ).fetchall()
        return [SavedProduct(id=row[0], **json.loads(row[1])) for row in rows]

    def save_product(self, product: Product, user_id: str = DEFAULT_USER) -> SavedProduct:
        """Saving a name that already exists updates it, so 'Keychain' and 'keychain' are one."""
        key = product.name.casefold()
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO products (user_id, name_key, data) VALUES (?, ?, ?) "
                "ON CONFLICT (user_id, name_key) DO UPDATE SET data = excluded.data",
                (user_id, key, product.model_dump_json()),
            )
            row = conn.execute(
                "SELECT id FROM products WHERE user_id = ? AND name_key = ?", (user_id, key)
            ).fetchone()
        return SavedProduct(id=row[0], **product.model_dump())

    def delete_product(self, product_id: int, user_id: str = DEFAULT_USER) -> bool:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM products WHERE id = ? AND user_id = ?", (product_id, user_id)
            )
        return cur.rowcount > 0
