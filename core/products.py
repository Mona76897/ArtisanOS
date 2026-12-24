"""The things a seller makes (keychain, bouquet), with the usual materials cost and hours.

Picking one in an order or quote fills those in, so they are not retyped every time.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class Product(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    materials_cost: float = Field(default=0.0, ge=0, le=1_000_000)
    hours: float | None = Field(default=None, ge=0, le=1000)  # 0 counts as "not set"

    @field_validator("name", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("hours", mode="before")
    @classmethod
    def _blank_hours(cls, value):
        return None if value in ("", 0, 0.0) else value


class SavedProduct(Product):
    id: int
