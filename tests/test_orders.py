from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from core.orders import (
    Order,
    OrderIn,
    OrderPatch,
    amount_owed,
    apply_patch,
    discount_given,
    earned_per_hour,
    final_price,
    new_order,
    summarize,
)

NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)


def make(**kw) -> Order:
    data = dict(customer="Priya", item="Bouquet", quoted_price=800, materials_cost=300, id=1)
    data.update(kw)
    data.setdefault("created_at", NOW.isoformat())
    return Order(**data)


def test_new_order_starts_in_making_and_unpaid():
    o = new_order(OrderIn(customer="  Priya ", item="Keychain", quoted_price=150))
    assert o.customer == "Priya"
    assert o.status == "making" and o.paid_at is None and o.hours is None


def test_blank_optional_fields_become_none():
    o = new_order(OrderIn(customer="A", item="B", quoted_price=1, due_date=""))
    assert o.due_date is None


def test_bad_values_are_rejected():
    with pytest.raises(ValidationError):
        OrderIn(customer="A", item="B", quoted_price=-1)
    with pytest.raises(ValidationError):
        OrderIn(customer="", item="B", quoted_price=1)
    with pytest.raises(ValidationError):
        new_order(OrderIn(customer="A", item="B", quoted_price=1, due_date="next friday"))


def test_final_price_uses_quote_until_a_real_amount_is_set():
    assert final_price(make()) == 800
    assert final_price(make(price_charged=650)) == 650
    assert final_price(make(price_charged=0)) == 0  # a free gift is a real price, not "unset"


def test_owed_only_when_delivered_and_unpaid():
    assert amount_owed(make(status="making")) == 0
    assert amount_owed(make(status="ready")) == 0
    assert amount_owed(make(status="delivered")) == 800
    assert amount_owed(make(status="delivered", price_charged=700)) == 700
    assert amount_owed(make(status="delivered", paid_at=NOW.isoformat())) == 0


def test_earned_per_hour_needs_paid_and_hours_and_subtracts_materials():
    paid = NOW.isoformat()
    assert earned_per_hour(make(hours=5, paid_at=paid)) == 100  # (800 - 300) / 5
    assert earned_per_hour(make(hours=5, paid_at=paid, price_charged=550)) == 50
    assert earned_per_hour(make(hours=5)) is None  # not paid yet
    assert earned_per_hour(make(paid_at=paid)) is None  # hours unknown


def test_discount_is_only_counted_when_price_dropped():
    assert discount_given(make()) == 0
    assert discount_given(make(price_charged=700)) == 100
    assert discount_given(make(price_charged=900)) == 0


def test_patch_changes_only_what_was_sent():
    o = new_order(OrderIn(customer="A", item="B", quoted_price=100))
    p = apply_patch(o, OrderPatch(notes="red"), NOW)
    assert p.notes == "red" and p.customer == "A" and p.quoted_price == 100


def test_patch_status_sets_and_clears_delivered_at():
    o = new_order(OrderIn(customer="A", item="B", quoted_price=100))
    d = apply_patch(o, OrderPatch(status="delivered"), NOW)
    assert d.delivered_at == NOW.isoformat()
    back = apply_patch(d, OrderPatch(status="ready"), NOW)
    assert back.delivered_at is None
    same = apply_patch(d, OrderPatch(status="delivered"), datetime(2027, 1, 1, tzinfo=UTC))
    assert same.delivered_at == NOW.isoformat()  # not reset by repeating the same status


def test_patch_paid_true_and_false():
    o = new_order(OrderIn(customer="A", item="B", quoted_price=100))
    p = apply_patch(o, OrderPatch(paid=True, pay_method="upi", pay_ref="T123"), NOW)
    assert p.paid_at == NOW.isoformat() and p.pay_method == "upi" and p.pay_ref == "T123"
    later = apply_patch(p, OrderPatch(paid=True), datetime(2027, 1, 1, tzinfo=UTC))
    assert later.paid_at == NOW.isoformat()  # paying twice does not move the date
    undone = apply_patch(p, OrderPatch(paid=False), NOW)
    assert undone.paid_at is None and undone.pay_method is None and undone.pay_ref == ""


def test_patch_can_clear_optional_fields_with_blank_or_null():
    start = new_order(OrderIn(customer="A", item="B", quoted_price=1))
    o = apply_patch(start, OrderPatch(hours=3, due_date="2026-12-20"), NOW)
    assert o.hours == 3 and o.due_date == "2026-12-20"
    cleared = apply_patch(o, OrderPatch(hours="", due_date=None), NOW)
    assert cleared.hours is None and cleared.due_date is None


def test_patch_rejects_invalid_values():
    o = new_order(OrderIn(customer="A", item="B", quoted_price=100))
    for bad in (
        OrderPatch(status="shipped"),
        OrderPatch(source="tv"),
        OrderPatch(quoted_price=-5),
        OrderPatch(hours=0),
        OrderPatch(customer=None),
        OrderPatch(due_date="soon"),
    ):
        with pytest.raises(ValueError):
            apply_patch(o, bad, NOW)


def test_summary_owed_money_and_age():
    orders = [
        make(id=1, status="delivered", delivered_at=datetime(2026, 12, 4, tzinfo=UTC).isoformat()),
        make(
            id=2,
            status="delivered",
            price_charged=500,
            delivered_at=datetime(2026, 12, 9, tzinfo=UTC).isoformat(),
        ),
        make(id=3, status="ready"),
    ]
    s = summarize(orders, planned_rate=100, today=date(2026, 12, 10))
    assert s.owed_total == 1300 and s.owed_count == 2
    assert s.oldest_owed_days == 6
    assert s.counts == {"making": 0, "ready": 1, "delivered": 2, "paid": 0}


def test_summary_real_hourly_is_weighted_by_hours_and_ignores_unpaid_or_unknown_hours():
    paid = NOW.isoformat()
    orders = [
        make(id=1, status="delivered", paid_at=paid, hours=5),  # keeps 500 over 5h
        make(
            id=2, status="delivered", paid_at=paid, hours=1, quoted_price=400, materials_cost=100
        ),  # keeps 300 over 1h
        make(id=3, status="delivered", paid_at=paid),  # no hours
        make(id=4, status="delivered", hours=9),  # unpaid
    ]
    s = summarize(orders, planned_rate=120, today=date(2026, 12, 10))
    assert s.avg_hourly == pytest.approx(800 / 6, abs=0.01)
    assert s.orders_with_hours == 2 and s.missing_hours == 1
    assert s.planned_rate == 120
    assert [low.id for low in s.lowest] == [1, 2]  # 100/h then 300/h


def test_summary_month_totals_and_discounts():
    this_month = datetime(2026, 12, 2, tzinfo=UTC).isoformat()
    last_month = datetime(2026, 11, 28, tzinfo=UTC).isoformat()
    orders = [
        make(id=1, status="delivered", paid_at=this_month, price_charged=700),
        make(id=2, status="delivered", paid_at=last_month),
    ]
    s = summarize(orders, planned_rate=None, today=date(2026, 12, 10))
    assert s.paid_this_month == 700 and s.discounts_this_month == 100


def test_empty_summary_is_all_zero_not_an_error():
    s = summarize([], planned_rate=None, today=date(2026, 12, 10))
    assert s.owed_total == 0 and s.avg_hourly is None and s.lowest == []
    assert s.oldest_owed_days is None


def started(at: datetime, **kw):
    base = new_order(OrderIn(customer="A", item="B", quoted_price=100))
    return apply_patch(base.model_copy(update=kw), OrderPatch(timer="start"), at)


def test_timer_start_pause_resume_adds_up_stretches():
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    o = started(t0)
    assert o.timer_started_at == t0.isoformat() and o.timer_seconds == 0
    o = apply_patch(o, OrderPatch(timer="pause"), t0.replace(minute=30))  # 30 min
    assert o.timer_seconds == 1800 and o.timer_started_at is None
    o = apply_patch(o, OrderPatch(timer="start"), t0.replace(hour=11))  # lunch break, back at 11
    o = apply_patch(o, OrderPatch(timer="pause"), t0.replace(hour=11, minute=45))  # 45 min
    assert o.timer_seconds == 1800 + 2700


def test_timer_start_twice_and_pause_twice_do_not_double_count():
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    o = started(t0)
    again = apply_patch(o, OrderPatch(timer="start"), t0.replace(minute=20))
    assert again.timer_started_at == t0.isoformat()  # keeps the original start
    paused = apply_patch(again, OrderPatch(timer="pause"), t0.replace(minute=30))
    twice = apply_patch(paused, OrderPatch(timer="pause"), t0.replace(hour=12))
    assert twice.timer_seconds == 1800


def test_timer_reset_and_unknown_action():
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    o = apply_patch(started(t0), OrderPatch(timer="pause"), t0.replace(minute=10))
    cleared = apply_patch(o, OrderPatch(timer="reset"), t0)
    assert cleared.timer_seconds == 0 and cleared.timer_started_at is None
    with pytest.raises(ValueError):
        apply_patch(o, OrderPatch(timer="rewind"), t0)


def test_timer_stops_by_itself_when_delivered_or_paid():
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    delivered = apply_patch(started(t0), OrderPatch(status="delivered"), t0.replace(hour=10))
    assert delivered.timer_seconds == 3600 and delivered.timer_started_at is None
    paid = apply_patch(started(t0), OrderPatch(paid=True), t0.replace(hour=10, minute=30))
    assert paid.timer_seconds == 5400 and paid.timer_started_at is None


def test_finished_orders_cannot_be_timed():
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    base = new_order(OrderIn(customer="A", item="B", quoted_price=1)).model_copy(
        update={"status": "delivered"}
    )
    with pytest.raises(ValueError):
        apply_patch(base, OrderPatch(timer="start"), t0)


def test_tracked_time_includes_the_running_stretch():
    from datetime import timedelta

    running_since = (datetime.now(UTC) - timedelta(minutes=90)).isoformat()
    o = make(timer_seconds=1800, timer_started_at=running_since)
    assert o.running is True
    assert 7190 <= o.tracked_seconds <= 7230  # 30 + 90 minutes
    assert o.tracked_hours == pytest.approx(2.0, abs=0.01)
    idle = make(timer_seconds=40)
    assert idle.running is False and idle.tracked_hours is None  # under a minute is nothing
    assert make(timer_seconds=5400).tracked_hours == 1.5


LINES = [
    {"name": "keychain", "price": 150, "materials_cost": 40, "hours": 1},
    {"name": "bouquet", "price": 700, "materials_cost": 300, "hours": 5},
]


def test_lines_are_added_up_into_the_order():
    from core.orders import OrderIn, new_order

    order = new_order(OrderIn(customer="Anu", lines=LINES))
    assert order.item == "keychain + bouquet"
    assert order.quoted_price == 850
    assert order.materials_cost == 340
    assert order.hours == 6


def test_hours_stay_unknown_when_any_item_has_none():
    from core.orders import OrderIn, new_order

    lines = [LINES[0], {"name": "bouquet", "price": 700}]
    order = new_order(OrderIn(customer="Anu", lines=lines))
    assert order.hours is None
    assert order.quoted_price == 850


def test_an_order_needs_an_item_or_lines():
    import pytest

    from core.orders import OrderIn, new_order

    with pytest.raises(ValueError, match="what the customer ordered"):
        new_order(OrderIn(customer="Anu"))


def test_earnings_per_hour_uses_the_totals():
    from core.orders import OrderIn, OrderPatch, apply_patch, earned_per_hour, new_order

    order = new_order(OrderIn(customer="Anu", lines=LINES))
    paid = apply_patch(order, OrderPatch(paid=True))
    assert earned_per_hour(paid) == (850 - 340) / 6


def test_changing_the_lines_changes_the_totals_and_empty_lines_keep_them_as_one_item():
    from core.orders import OrderIn, OrderPatch, apply_patch, new_order

    order = new_order(OrderIn(customer="Anu", lines=LINES))
    cheaper = apply_patch(order, OrderPatch(lines=[LINES[0]]))
    assert cheaper.quoted_price == 150
    assert cheaper.item == "keychain"
    single = apply_patch(order, OrderPatch(lines=[], item="gift set", quoted_price=800))
    assert single.lines == []
    assert single.item == "gift set"
    assert single.quoted_price == 800


def test_average_per_hour_subtracts_other_costs_like_each_order_does():
    order = make(
        quoted_price=1374,
        materials_cost=360,
        hours=5,
        other_costs=157.44,
        status="delivered",
        paid_at=NOW.isoformat(),
    )
    assert round(earned_per_hour(order), 2) == 171.31
    assert summarize([order], 100, today=NOW.date()).avg_hourly == 171.31
