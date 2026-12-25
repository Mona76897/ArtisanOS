"""Quote messages for custom orders.

The price comes from calculate_price (the same maths as listings). The wording is a fixed
template, not AI, so the number in the message is always the number that was calculated.
"""

from __future__ import annotations

from pydantic import BaseModel

from core.pricing import PriceBreakdown, calculate_price
from core.profile import SellerProfile

SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}


class Quote(BaseModel):
    price: float
    deposit: float
    breakdown: PriceBreakdown
    message: str


def money(amount: float, currency: str) -> str:
    symbol = SYMBOLS.get(currency, currency + " ")
    return f"{symbol}{amount:,.0f}" if float(amount).is_integer() else f"{symbol}{amount:,.2f}"


def build_quote(
    profile: SellerProfile,
    item: str,
    materials_cost: float,
    hours: float,
    customer: str = "",
    days: int | None = None,
    deposit_pct: float = 0.0,
) -> Quote:
    breakdown = calculate_price(
        materials_cost=materials_cost,
        hours=hours,
        hourly_rate=profile.hourly_rate,
        fee_pct=profile.fee_pct,
        fixed_fee=profile.fixed_fee,
        round_to=profile.round_to,
        currency=profile.currency,
        packaging_cost=profile.packaging_cost,
        courier_cost=profile.courier_cost,
        margin_pct=profile.margin_pct,
    )
    price = breakdown.price
    deposit = round(price * deposit_pct) if deposit_pct > 0 else 0.0

    greeting = f"Hi {customer.strip()}!" if customer.strip() else "Hi!"
    lines = [
        f"{greeting} Thank you for asking about a custom {item.strip()}.",
        f"It will be {money(price, profile.currency)}.",
    ]
    if days:
        lines.append(f"I can have it ready in about {days} day{'s' if days != 1 else ''}.")
    if deposit:
        advance = money(deposit, profile.currency)
        lines.append(f"To start, I take {advance} in advance and the rest on delivery.")
        if profile.upi_id:
            lines.append(f"UPI ID: {profile.upi_id}")
    lines.append("Let me know if you'd like me to go ahead.")
    return Quote(price=price, deposit=deposit, breakdown=breakdown, message="\n".join(lines))
