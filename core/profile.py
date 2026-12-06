"""Saved seller settings, so the seller never retypes them.

hourly_rate has no default on purpose: a silent default of 0 would under-price every item.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class SellerProfile(BaseModel):
    voice: str = Field(default="", max_length=500)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    hourly_rate: float = Field(ge=0)
    packaging_cost: float = Field(default=0.0, ge=0)
    courier_cost: float = Field(default=0.0, ge=0)  # 0 if shipping is charged separately
    margin_pct: float = Field(default=0.0, ge=0, le=5)  # fraction: 0.15 means 15%
    fee_pct: float = Field(default=0.0, ge=0, lt=1)  # fraction of the sale price
    fixed_fee: float = Field(default=0.0, ge=0)
    round_to: float = Field(default=1.0, gt=0)
