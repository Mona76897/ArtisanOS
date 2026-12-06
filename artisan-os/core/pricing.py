"""Pricing logic for handmade items.

Formula
-------
    labour     = hours * hourly_rate
    cost_base  = materials + packaging + labour
    margin     = cost_base * margin_pct             # profit on top of your own pay
    subtotal   = cost_base + margin + courier
    price      = (subtotal + fixed_fee) / (1 - fee_pct)   # fees are charged on the SALE price
    price      = rounded UP to the nearest `round_to`

Fees are taken as a percentage of what the buyer pays, so the price has to be grossed up
(dividing by 1 - fee_pct) or the fees would eat into your earnings. A plain
`subtotal * (1 + fee_pct)` under-charges.

Set courier_cost to 0 if you charge shipping to the buyer separately.
Platform fee rates change, so nothing is hard-coded here. Pass the current rates yourself.
"""

from __future__ import annotations

import math

from pydantic import BaseModel


class PriceBreakdown(BaseModel):
    materials: float
    packaging: float = 0.0
    courier: float = 0.0
    labour: float
    margin: float = 0.0
    fees: float
    price: float
    currency: str = "INR"


def calculate_price(
    materials_cost: float,
    hours: float,
    hourly_rate: float,
    fee_pct: float = 0.0,
    fixed_fee: float = 0.0,
    round_to: float = 1.0,
    currency: str = "INR",
    packaging_cost: float = 0.0,
    courier_cost: float = 0.0,
    margin_pct: float = 0.0,
) -> PriceBreakdown:
    """Return a price that covers costs, your time, a margin and selling fees.

    fee_pct and margin_pct are fractions (0.08 means 8%), not percentage numbers.
    """
    non_negative = {
        "materials_cost": materials_cost,
        "hours": hours,
        "hourly_rate": hourly_rate,
        "fixed_fee": fixed_fee,
        "packaging_cost": packaging_cost,
        "courier_cost": courier_cost,
        "margin_pct": margin_pct,
    }
    for name, value in non_negative.items():
        if value < 0:
            raise ValueError(f"{name} must not be negative")
    if not 0 <= fee_pct < 1:
        raise ValueError("fee_pct must be a fraction from 0 up to (not including) 1")
    if round_to <= 0:
        raise ValueError("round_to must be positive")

    labour = hours * hourly_rate
    cost_base = materials_cost + packaging_cost + labour
    margin = cost_base * margin_pct
    subtotal = cost_base + margin + courier_cost
    raw_price = (subtotal + fixed_fee) / (1 - fee_pct)

    # Round UP so rounding never cuts into your earnings.
    price = math.ceil(raw_price / round_to - 1e-9) * round_to
    fees = price * fee_pct + fixed_fee

    return PriceBreakdown(
        materials=round(materials_cost, 2),
        packaging=round(packaging_cost, 2),
        courier=round(courier_cost, 2),
        labour=round(labour, 2),
        margin=round(margin, 2),
        fees=round(fees, 2),
        price=round(price, 2),
        currency=currency,
    )
