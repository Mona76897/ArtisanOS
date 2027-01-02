"""Orders: who ordered what, what it cost, whether it is paid, and what the work really earned.

Everything here is plain functions on plain data, so it is easy to test and to move to any cloud.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, computed_field, field_validator, model_validator

MAX_TIMER_SECONDS = 100 * 3600
Money = Annotated[float, Field(ge=0, le=10_000_000)]
Source = Literal["instagram", "whatsapp", "in_person", "other"]
Status = Literal["making", "ready", "delivered"]
PayMethod = Literal["upi", "cash", "other"]


def _blank_to_none(value):
    return None if isinstance(value, str) and value.strip() == "" else value


class OrderLine(BaseModel):
    """One item inside an order, with its own cost, time and price.

    A line with adjustment=True is a customer change added after the order began. It may be
    negative (a flower taken out) and it does not need hours of its own.
    """

    name: str = Field(min_length=1, max_length=80)
    price: float = Field(ge=-10_000_000, le=10_000_000)
    materials_cost: float = Field(default=0.0, ge=-10_000_000, le=10_000_000)
    hours: float | None = Field(
        default=None, ge=-1000, le=1000
    )  # ge, not gt: Gemini has no exclusiveMinimum
    adjustment: bool = False

    @model_validator(mode="after")
    def _only_changes_go_negative(self):
        if not self.adjustment and (
            self.price < 0 or self.materials_cost < 0 or (self.hours or 0) < 0
        ):
            raise ValueError("price, materials and hours cannot be negative")
        return self

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("hours", mode="before")
    @classmethod
    def _blank_hours(cls, value):
        return _blank_to_none(value) or None


class OrderChange(BaseModel):
    """One customer change after the order began, and what it did to the price."""

    at: str
    note: str = Field(min_length=1, max_length=200)
    old_price: float
    new_price: float
    materials_delta: float = 0.0
    hours_delta: float = 0.0
    old_due: str | None = None
    new_due: str | None = None
    agreed_at: str | None = None


class OrderData(BaseModel):
    customer: str = Field(min_length=1, max_length=80)
    item: str = Field(min_length=1, max_length=120)
    source: Source = "instagram"
    quoted_price: Money
    materials_cost: Money = 0.0
    due_date: str | None = None  # YYYY-MM-DD
    notes: str = Field(default="", max_length=500)
    status: Status = "making"
    hours: float | None = Field(default=None, gt=0, le=1000)
    price_charged: Money | None = None  # what they really paid; None means the quoted price
    paid_at: str | None = None
    pay_method: PayMethod | None = None
    pay_ref: str = Field(default="", max_length=80)
    delivered_at: str | None = None
    # A stopwatch: seconds already counted, plus when it was last started (None = paused).
    timer_seconds: int = Field(default=0, ge=0, le=MAX_TIMER_SECONDS)
    timer_started_at: str | None = None
    # Several items in one order. When present, item, quoted_price, materials_cost and (if every
    # item has hours) hours are worked out from the lines, so the rest of the app is unchanged.
    lines: list[OrderLine] = Field(default_factory=list, max_length=20)
    # Packaging, courier and fees you really paid for this order. None means not entered yet.
    other_costs: Money | None = None
    changes: list[OrderChange] = Field(default_factory=list, max_length=20)

    @model_validator(mode="before")
    @classmethod
    def _fill_from_lines(cls, data):
        lines = data.get("lines") if isinstance(data, dict) else None
        if not lines:
            return data
        parsed = [
            line if isinstance(line, OrderLine) else OrderLine.model_validate(line)
            for line in lines
        ]
        names = " + ".join(line.name for line in parsed if not line.adjustment) or parsed[0].name
        data = dict(data)
        data["item"] = names if len(names) <= 120 else names[:119] + "…"
        data["quoted_price"] = round(sum(line.price for line in parsed), 2)
        data["materials_cost"] = round(sum(line.materials_cost for line in parsed), 2)
        if all(line.hours or line.adjustment for line in parsed):
            total = round(sum(line.hours or 0 for line in parsed), 2)
            data["hours"] = total if total > 0 else None
        return data

    @field_validator("customer", "item", "notes", "pay_ref", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator(
        "due_date", "hours", "price_charged", "pay_method", "other_costs", mode="before"
    )
    @classmethod
    def _blank(cls, value):
        return _blank_to_none(value)

    @field_validator("due_date")
    @classmethod
    def _valid_date(cls, value):
        if value is not None:
            try:
                date.fromisoformat(value)
            except ValueError:
                raise ValueError("due_date must look like 2026-12-20") from None
        return value


class OrderIn(BaseModel):
    """What the seller types when a new order comes in."""

    customer: str = Field(min_length=1, max_length=80)
    item: str = Field(default="", max_length=120)  # may be left out when lines are given
    source: Source = "instagram"
    quoted_price: Money = 0.0  # may be left out when lines are given
    materials_cost: Money = 0.0
    due_date: str | None = None
    notes: str = Field(default="", max_length=500)
    lines: list[OrderLine] = Field(default_factory=list, max_length=20)


class OrderPatch(BaseModel):
    """Any subset of fields. Only the fields actually sent are changed."""

    customer: str | None = None
    item: str | None = None
    source: str | None = None
    quoted_price: float | None = None
    materials_cost: float | None = None
    due_date: str | None = None
    notes: str | None = None
    status: str | None = None
    hours: float | str | None = None
    price_charged: float | str | None = None
    other_costs: float | str | None = None
    pay_method: str | None = None
    pay_ref: str | None = None
    paid: bool | None = None
    timer: str | None = None  # "start", "pause" or "reset"
    lines: list[OrderLine] | None = None  # an empty list goes back to a single item


class Order(OrderData):
    id: int
    created_at: str

    # Worked out here once, so the web page never repeats the money maths.
    @computed_field
    @property
    def amount(self) -> float:
        """What this order is worth: the real price if set, otherwise the quote."""
        return final_price(self)

    @computed_field
    @property
    def owed(self) -> float:
        return amount_owed(self)

    @computed_field
    @property
    def per_hour(self) -> float | None:
        value = earned_per_hour(self)
        return None if value is None else round(value, 2)

    @computed_field
    @property
    def running(self) -> bool:
        return self.timer_started_at is not None

    @computed_field
    @property
    def tracked_seconds(self) -> int:
        """Time counted so far, including the stretch that is running right now."""
        total = self.timer_seconds + _elapsed(self.timer_started_at, datetime.now(UTC))
        return min(total, MAX_TIMER_SECONDS)

    @computed_field
    @property
    def tracked_hours(self) -> float | None:
        """The timer as hours, ready to use. Under a minute counts as nothing."""
        return round(self.tracked_seconds / 3600, 2) if self.tracked_seconds >= 60 else None


def new_order(order_in: OrderIn) -> OrderData:
    values = order_in.model_dump()
    if not values["lines"] and not values["item"].strip():
        raise ValueError("Say what the customer ordered")
    return OrderData.model_validate(values)


def _elapsed(started_at: str | None, now: datetime) -> int:
    if not started_at:
        return 0
    return max(0, int((now - datetime.fromisoformat(started_at)).total_seconds()))


def _stop_timer(merged: dict, now: datetime) -> None:
    """Add the running stretch to the total and pause. Does nothing if already paused."""
    if merged.get("timer_started_at"):
        total = merged["timer_seconds"] + _elapsed(merged["timer_started_at"], now)
        merged["timer_seconds"] = min(total, MAX_TIMER_SECONDS)
        merged["timer_started_at"] = None


def apply_patch(data: OrderData, patch: OrderPatch, now: datetime | None = None) -> OrderData:
    """Return the order with the patch applied. Raises ValueError if anything is invalid."""
    now = now or datetime.now(UTC)
    changes = patch.model_dump(exclude_unset=True)
    paid = changes.pop("paid", None)
    timer = changes.pop("timer", None)
    merged = {**data.model_dump(), **changes}

    if "status" in changes and changes["status"] != data.status:
        merged["delivered_at"] = now.isoformat() if changes["status"] == "delivered" else None

    if paid is True and data.paid_at is None:
        merged["paid_at"] = now.isoformat()
    elif paid is False:
        merged["paid_at"] = None
        merged["pay_method"] = None
        merged["pay_ref"] = ""

    if timer is not None:
        if timer == "start":
            if data.status == "delivered" or data.paid_at is not None:
                raise ValueError("This order is finished. Edit its hours instead of timing it.")
            if not merged["timer_started_at"]:
                merged["timer_started_at"] = now.isoformat()
        elif timer == "pause":
            _stop_timer(merged, now)
        elif timer == "reset":
            merged["timer_seconds"] = 0
            merged["timer_started_at"] = None
        else:
            raise ValueError("timer must be start, pause or reset")

    # The work is over once the order is handed over or paid, so stop counting.
    handed_over = merged["status"] == "delivered" and data.status != "delivered"
    just_paid = paid is True and data.paid_at is None
    if handed_over or just_paid:
        _stop_timer(merged, now)

    return OrderData.model_validate(merged)


def final_price(order: OrderData) -> float:
    return order.quoted_price if order.price_charged is None else order.price_charged


def amount_owed(order: OrderData) -> float:
    """Money you are waiting for: handed over but not yet paid."""
    return final_price(order) if order.status == "delivered" and order.paid_at is None else 0.0


def earned_per_hour(order: OrderData) -> float | None:
    """Real earnings per hour after materials and, when entered, packaging, courier and fees.

    Only for paid orders with hours known."""
    if order.paid_at is None or not order.hours:
        return None
    return (final_price(order) - order.materials_cost - (order.other_costs or 0)) / order.hours


def discount_given(order: OrderData) -> float:
    if order.price_charged is None:
        return 0.0
    return max(0.0, order.quoted_price - order.price_charged)


class LowEarner(BaseModel):
    id: int
    item: str
    customer: str
    per_hour: float


class Summary(BaseModel):
    owed_total: float
    owed_count: int
    oldest_owed_days: int | None
    paid_this_month: float
    discounts_this_month: float
    avg_hourly: float | None  # real earnings per hour across paid orders with hours
    planned_rate: float | None  # the hourly rate in the seller's settings
    orders_with_hours: int
    missing_hours: int  # paid orders with no hours, so they are left out of avg_hourly
    lowest: list[LowEarner]
    counts: dict[str, int]


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def summarize(
    orders: list[Order], planned_rate: float | None, today: date | None = None
) -> Summary:
    today = today or datetime.now(UTC).date()
    owed = [o for o in orders if o.status == "delivered" and o.paid_at is None]

    ages = [(today - _parse(o.delivered_at).date()).days for o in owed if o.delivered_at]
    paid = [o for o in orders if o.paid_at is not None]
    first_of_month = today.replace(day=1)
    this_month = [o for o in paid if _parse(o.paid_at).date().replace(day=1) == first_of_month]

    with_hours = [o for o in paid if o.hours]
    avg = None
    if with_hours:
        total_hours = sum(o.hours for o in with_hours)
        total_kept = sum(
            final_price(o) - o.materials_cost - (o.other_costs or 0) for o in with_hours
        )
        avg = total_kept / total_hours

    ranked = sorted(with_hours, key=lambda o: earned_per_hour(o))
    lowest = [
        LowEarner(id=o.id, item=o.item, customer=o.customer, per_hour=round(earned_per_hour(o), 2))
        for o in ranked[:3]
    ]

    counts = {"making": 0, "ready": 0, "delivered": 0, "paid": len(paid)}
    for o in orders:
        counts[o.status] += 1

    return Summary(
        owed_total=round(sum(amount_owed(o) for o in owed), 2),
        owed_count=len(owed),
        oldest_owed_days=max(ages) if ages else None,
        paid_this_month=round(sum(final_price(o) for o in this_month), 2),
        discounts_this_month=round(sum(discount_given(o) for o in this_month), 2),
        avg_hourly=None if avg is None else round(avg, 2),
        planned_rate=planned_rate,
        orders_with_hours=len(with_hours),
        missing_hours=len(paid) - len(with_hours),
        lowest=lowest,
        counts=counts,
    )
