"""Payment reminder wording for orders that were handed over but not paid yet.

A fixed template, not AI: the amount in the message is always the amount the order shows.
The tone stays friendly at first and gets a little firmer after FIRM_AFTER_DAYS.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from pydantic import BaseModel

from core.orders import Order, amount_owed
from core.quote import money

IST = timezone(timedelta(hours=5, minutes=30))

FIRM_AFTER_DAYS = 14


class Reminder(BaseModel):
    days_waiting: int
    firm: bool
    message: str


def days_waiting(order: Order, today: date) -> int:
    """Whole days since the order was handed over (or created, if that was never recorded)."""
    stamp = datetime.fromisoformat(order.delivered_at or order.created_at)
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(IST)  # saved in UTC; `today` is the seller's day in India
    start = stamp.date()
    return max(0, (today - start).days)


def build_reminder(order: Order, currency: str, today: date, upi_id: str = "") -> Reminder:
    """Raises ValueError if nothing is owed, so a paid order never gets a reminder."""
    owed = amount_owed(order)
    if owed <= 0:
        raise ValueError("This order is not waiting for payment")

    days = days_waiting(order, today)
    firm = days >= FIRM_AFTER_DAYS
    amount = money(owed, currency)
    waiting = "today" if days == 0 else f"{days} day{'s' if days != 1 else ''} ago"

    lines = [
        f"Hi {order.customer}!",
        f"I hope you are enjoying your {order.item}, which I handed over {waiting}."
        if days
        else f"I hope you are enjoying your {order.item}.",
    ]
    if firm:
        lines.append(
            f"The payment of {amount} is still pending. "
            "Could you please send it today, or let me know when you can?"
        )
    else:
        lines.append(f"This is a small reminder that the payment of {amount} is still pending.")
        lines.append("You can pay by UPI or cash, whichever is easier for you.")
    if upi_id:
        lines.append(f"UPI ID: {upi_id}")
    lines.append("Thank you so much!")
    return Reminder(days_waiting=days, firm=firm, message="\n".join(lines))
