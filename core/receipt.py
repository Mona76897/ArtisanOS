"""Thank-you receipt wording for an order that has been paid.

A fixed template, not AI: the amount is what was really received, after any discount.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pydantic import BaseModel

from core.orders import Order, final_price
from core.quote import money

IST = timezone(timedelta(hours=5, minutes=30))  # the seller reads dates in India time
METHOD_NAMES = {"upi": "UPI", "cash": "cash", "other": "payment"}


class Receipt(BaseModel):
    message: str


def build_receipt(order: Order, currency: str) -> Receipt:
    """Raises ValueError if the order has not been paid, so no receipt is made too early."""
    if order.paid_at is None:
        raise ValueError("This order has not been paid yet")
    paid_on = datetime.fromisoformat(order.paid_at).astimezone(IST).strftime("%d %b %Y").lstrip("0")
    how = f" by {METHOD_NAMES[order.pay_method]}" if order.pay_method else ""
    lines = [
        f"Hi {order.customer}!",
        f"I have received {money(final_price(order), currency)}{how} "
        f"for your {order.item} on {paid_on}.",
    ]
    if order.pay_ref:
        lines.append(f"Reference: {order.pay_ref}")
    lines.append("Thank you so much for your order. I hope you love it!")
    return Receipt(message="\n".join(lines))
