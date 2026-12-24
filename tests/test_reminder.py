from datetime import UTC, date, datetime

import pytest

from core.orders import Order
from core.reminder import FIRM_AFTER_DAYS, build_reminder, days_waiting

DELIVERED = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
TODAY = date(2026, 12, 15)


def owed_order(**kw) -> Order:
    data = dict(
        id=1,
        customer="Priya",
        item="Bouquet",
        quoted_price=800,
        status="delivered",
        created_at=DELIVERED.isoformat(),
        delivered_at=DELIVERED.isoformat(),
    )
    data.update(kw)
    return Order(**data)


def test_friendly_message_has_name_item_amount_and_days():
    r = build_reminder(owed_order(), "INR", TODAY)
    assert r.days_waiting == 5 and not r.firm
    assert r.message.startswith("Hi Priya!")
    assert "Bouquet" in r.message and "₹800" in r.message and "5 days ago" in r.message


def test_amount_follows_the_price_actually_agreed():
    assert "₹650" in build_reminder(owed_order(price_charged=650), "INR", TODAY).message


def test_gets_firmer_after_two_weeks():
    late = date(2026, 12, 10 + FIRM_AFTER_DAYS)
    r = build_reminder(owed_order(), "INR", late)
    assert r.firm and "still pending" in r.message and "small reminder" not in r.message


def test_same_day_and_one_day_wording():
    assert "today" not in build_reminder(owed_order(), "INR", date(2026, 12, 10)).message
    assert "1 day ago" in build_reminder(owed_order(), "INR", date(2026, 12, 11)).message


def test_falls_back_to_created_date_and_never_goes_negative():
    o = owed_order(delivered_at=None)
    assert days_waiting(o, TODAY) == 5
    assert days_waiting(o, date(2026, 12, 1)) == 0


@pytest.mark.parametrize("kw", [{"status": "making"}, {"paid_at": DELIVERED.isoformat()}])
def test_no_reminder_when_nothing_is_owed(kw):
    with pytest.raises(ValueError, match="not waiting"):
        build_reminder(owed_order(**kw), "INR", TODAY)
