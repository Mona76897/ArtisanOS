"""When a customer changes an order after it began: two more flowers, a different colour.

The change is added as an adjustment line, so the order total, materials and hours stay correct
everywhere, and a record of what changed (and whether the customer agreed) is kept beside it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from pydantic import BaseModel, Field, field_validator

from core.orders import OrderChange, OrderData, OrderLine
from core.quote import money

MAX_CHANGES = 20


class ChangeIn(BaseModel):
    note: str = Field(min_length=1, max_length=200)
    price_delta: float = Field(default=0.0, ge=-1_000_000, le=1_000_000)
    materials_delta: float = Field(default=0.0, ge=-1_000_000, le=1_000_000)
    hours_delta: float = Field(default=0.0, ge=-1000, le=1000)
    new_due_date: str | None = None
    agreed: bool = False  # the customer has already said yes

    @field_validator("note", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("new_due_date", mode="before")
    @classmethod
    def _date(cls, value):
        if value in (None, ""):
            return None
        try:
            date.fromisoformat(value)
        except (TypeError, ValueError):
            raise ValueError("The new ready date must look like 2026-12-20") from None
        return value


def add_change(order: OrderData, change: ChangeIn, now: datetime | None = None) -> OrderData:
    """The order with the change applied. Raises ValueError if it cannot be."""
    now = now or datetime.now(UTC)
    if order.paid_at is not None:
        raise ValueError("This order is already paid. Make a new order for the extra work.")
    if len(order.changes) >= MAX_CHANGES:
        raise ValueError("This order has too many changes. Make a new order for the rest.")

    lines = list(order.lines) or [
        OrderLine(
            name=order.item[:80],
            price=order.quoted_price,
            materials_cost=order.materials_cost,
            hours=order.hours,
        )
    ]
    if len(lines) >= 20:
        raise ValueError("This order has too many items to add a change.")
    lines.append(
        OrderLine(
            name=f"Change: {change.note}"[:80],
            price=change.price_delta,
            materials_cost=change.materials_delta,
            hours=change.hours_delta or None,
            adjustment=True,
        )
    )
    record = OrderChange(
        at=now.isoformat(),
        note=change.note,
        old_price=order.quoted_price,
        new_price=0.0,  # filled in below, from the validated order
        materials_delta=change.materials_delta,
        hours_delta=change.hours_delta,
        old_due=order.due_date,
        new_due=change.new_due_date,
        agreed_at=now.isoformat() if change.agreed else None,
    )
    values = order.model_dump()
    values["lines"] = [line.model_dump() for line in lines]
    values["changes"] = [*(c.model_dump() for c in order.changes), record.model_dump()]
    if change.new_due_date:
        values["due_date"] = change.new_due_date
    updated = OrderData.model_validate(values)  # raises if the total would go below zero
    updated.changes[-1].new_price = updated.quoted_price
    return updated


def agree_change(order: OrderData, index: int, now: datetime | None = None) -> OrderData:
    if not 0 <= index < len(order.changes):
        raise ValueError("There is no such change")
    now = now or datetime.now(UTC)
    values = order.model_dump()
    if values["changes"][index]["agreed_at"] is None:
        values["changes"][index]["agreed_at"] = now.isoformat()
    return OrderData.model_validate(values)


def _day(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d %b %Y").lstrip("0")


class ChangeMessage(BaseModel):
    message: str


def build_change_message(order: OrderData, index: int, currency: str) -> ChangeMessage:
    """The WhatsApp message that asks the customer to agree to the new price."""
    if not 0 <= index < len(order.changes):
        raise ValueError("There is no such change")
    change = order.changes[index]
    old, new = money(change.old_price, currency), money(change.new_price, currency)
    if change.new_price > change.old_price:
        price = f"the price for your {order.item} goes from {old} to {new}."
    elif change.new_price < change.old_price:
        price = f"the price for your {order.item} comes down from {old} to {new}."
    else:
        price = f"the price for your {order.item} stays {new}."
    lines = [f"Hi {order.customer}!", f"With the change you asked for ({change.note}), {price}"]
    if change.new_due and change.new_due != change.old_due:
        lines.append(f"It will be ready by {_day(change.new_due)}.")
    lines.append("Shall I go ahead with this?")
    return ChangeMessage(message="\n".join(lines))
