"""Storage behind a small interface.

Phase 1 uses SQLite. Moving to DynamoDB, Cosmos DB or Firestore later means writing one new
class that implements `Storage`; nothing else changes.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from core.listing import Listing
from core.orders import Order, OrderData
from core.pricing import PriceBreakdown
from core.products import Product, SavedProduct
from core.profile import SellerProfile

DEFAULT_USER = "default"


class User(BaseModel):
    id: int
    email: str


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
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ai_usage (
                    user_id TEXT NOT NULL,
                    day TEXT NOT NULL,
                    used INTEGER NOT NULL,
                    PRIMARY KEY (user_id, day)
                );
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    name_key TEXT NOT NULL,
                    data TEXT NOT NULL,
                    UNIQUE (user_id, name_key)
                );
                """
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
            if "recovery_hash" not in columns:  # accounts made before recovery keys existed
                conn.execute("ALTER TABLE users ADD COLUMN recovery_hash TEXT")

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

    # ---- accounts and AI usage (not scoped to one user, so not part of UserStorage) ----

    def create_user(
        self, email: str, password_hash: str, recovery_hash: str | None = None
    ) -> User | None:
        """None if the email is taken. The first account adopts the data that was saved before
        accounts existed, so nothing from a local test run is lost."""
        with closing(self._connect()) as conn, conn:
            first = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
            try:
                cur = conn.execute(
                    "INSERT INTO users (email, password_hash, created_at, recovery_hash)"
                    " VALUES (?, ?, ?, ?)",
                    (email, password_hash, datetime.now(UTC).isoformat(), recovery_hash),
                )
            except sqlite3.IntegrityError:
                return None
            new_id = str(cur.lastrowid)
            if first:
                for table in ("profiles", "listings", "orders", "products"):
                    conn.execute(
                        f"UPDATE {table} SET user_id = ? WHERE user_id = ?",
                        (new_id, DEFAULT_USER),
                    )
        return User(id=cur.lastrowid, email=email)

    def find_user(self, email: str) -> tuple[User, str] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT id, email, password_hash FROM users WHERE email = ?", (email,)
            ).fetchone()
        return (User(id=row[0], email=row[1]), row[2]) if row else None

    def find_recovery(self, email: str) -> tuple[User, str | None] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT id, email, recovery_hash FROM users WHERE email = ?", (email,)
            ).fetchone()
        return (User(id=row[0], email=row[1]), row[2]) if row else None

    def set_credentials(
        self, user_id: int, password_hash: str | None, recovery_hash: str | None
    ) -> None:
        """Change the password, the recovery key or both. None leaves that one as it is."""
        with closing(self._connect()) as conn, conn:
            if password_hash is not None:
                conn.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id)
                )
            if recovery_hash is not None:
                conn.execute(
                    "UPDATE users SET recovery_hash = ? WHERE id = ?", (recovery_hash, user_id)
                )

    def get_user(self, user_id: int) -> User | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT id, email FROM users WHERE id = ?", (user_id,)).fetchone()
        return User(id=row[0], email=row[1]) if row else None

    def use_ai_today(self, user_id: str, day: str, limit: int) -> bool:
        """Count one AI request for this day. False (and no count) once the day's limit is hit."""
        with closing(self._connect()) as conn, conn:
            conn.execute("INSERT OR IGNORE INTO ai_usage VALUES (?, ?, 0)", (user_id, day))
            cur = conn.execute(
                "UPDATE ai_usage SET used = used + 1 WHERE user_id = ? AND day = ? AND used < ?",
                (user_id, day, limit),
            )
        return cur.rowcount > 0


class UserStorage:
    """The storage of one signed-in person: every call is for that user and nobody else."""

    def __init__(self, storage: SQLiteStorage, user_id: int):
        self._storage = storage
        self._user_id = str(user_id)

    def __getattr__(self, name: str):
        method = getattr(self._storage, name)
        return partial(method, user_id=self._user_id)
