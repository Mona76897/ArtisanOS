from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api import main
from core.changes import ChangeIn, add_change, agree_change, build_change_message
from core.costs import suggest_other_costs
from core.orders import OrderData, OrderLine, earned_per_hour
from core.profile import SellerProfile

NOW = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)


def bouquet(**kw) -> OrderData:
    data = dict(
        customer="Ravi",
        item="Purple bouquet",
        quoted_price=1200,
        materials_cost=250,
        hours=4,
        due_date="2027-01-15",
    )
    data.update(kw)
    return OrderData(**data)


# ---- earnings now count packaging, courier and fees ----


def test_earnings_subtract_the_other_costs_you_entered():
    paid = dict(paid_at=NOW.isoformat(), price_charged=1500, materials_cost=250, hours=4)
    assert earned_per_hour(bouquet(**paid)) == 312.5  # (1500 - 250) / 4, as before
    assert earned_per_hour(bouquet(other_costs=160, **paid)) == 272.5  # (1500 - 250 - 160) / 4


def test_suggested_costs_come_from_shop_settings():
    profile = SellerProfile(
        hourly_rate=100, packaging_cost=50, courier_cost=80, fee_pct=0.02, fixed_fee=0
    )
    s = suggest_other_costs(profile, 1500)
    assert s.amount == 160 and "packaging ₹50" in s.summary and "fees ₹30" in s.summary
    empty = suggest_other_costs(SellerProfile(hourly_rate=100), 500)
    assert empty.amount == 0 and "nothing set" in empty.summary


# ---- a customer changes the order ----


def test_change_adds_price_materials_hours_and_keeps_the_original_line():
    change = ChangeIn(
        note="2 extra flowers",
        price_delta=350,
        materials_delta=60,
        hours_delta=1.5,
        new_due_date="2027-01-20",
    )
    o = add_change(bouquet(), change, NOW)
    assert o.quoted_price == 1550 and o.materials_cost == 310 and o.hours == 5.5
    assert o.due_date == "2027-01-20" and o.item == "Purple bouquet"  # name has no change text
    assert [line.adjustment for line in o.lines] == [False, True]
    assert o.lines[0].price == 1200  # the original quote is still visible
    record = o.changes[0]
    assert (record.old_price, record.new_price) == (1200, 1550)
    assert (record.old_due, record.new_due) == ("2027-01-15", "2027-01-20")
    assert record.agreed_at is None


def test_a_change_without_extra_hours_keeps_the_hours():
    o = add_change(bouquet(), ChangeIn(note="new colour"), NOW)
    assert o.quoted_price == 1200 and o.hours == 4 and o.changes[0].new_price == 1200


def test_changes_stack_and_a_price_can_come_down():
    o = add_change(bouquet(), ChangeIn(note="more flowers", price_delta=300), NOW)
    o = add_change(o, ChangeIn(note="no ribbon", price_delta=-50, materials_delta=-10), NOW)
    assert o.quoted_price == 1450 and o.materials_cost == 240 and len(o.changes) == 2
    assert o.changes[1].old_price == 1500 and o.changes[1].new_price == 1450


def test_change_on_a_multi_item_order_keeps_every_item():
    base = bouquet(
        lines=[
            OrderLine(name="Bouquet", price=1000, hours=3),
            OrderLine(name="Keychain", price=200, hours=1),
        ]
    )
    o = add_change(base, ChangeIn(note="heart charm", price_delta=40, hours_delta=0.5), NOW)
    assert o.quoted_price == 1240 and o.hours == 4.5 and o.item == "Bouquet + Keychain"


def test_order_with_unknown_hours_stays_unknown():
    o = add_change(bouquet(hours=None), ChangeIn(note="x", price_delta=10, hours_delta=1), NOW)
    assert o.hours is None and o.quoted_price == 1210


def test_change_cannot_make_the_total_negative_or_touch_a_paid_order():
    with pytest.raises(ValueError):
        add_change(bouquet(), ChangeIn(note="free?", price_delta=-5000), NOW)
    with pytest.raises(ValueError, match="already paid"):
        add_change(bouquet(paid_at=NOW.isoformat()), ChangeIn(note="late", price_delta=10), NOW)


def test_change_input_is_checked():
    for bad in [{"note": " "}, {"note": "x", "new_due_date": "soon"}]:
        with pytest.raises(ValidationError):
            ChangeIn(**bad)
    assert ChangeIn(note="x", new_due_date="").new_due_date is None


def test_ordinary_lines_still_cannot_be_negative():
    with pytest.raises(ValidationError):
        OrderLine(name="x", price=-1)
    with pytest.raises(ValidationError):
        OrderLine(name="x", price=10, hours=-1)


def test_agree_marks_the_change_once():
    o = add_change(bouquet(), ChangeIn(note="x", price_delta=10), NOW)
    o = agree_change(o, 0, NOW)
    first = o.changes[0].agreed_at
    assert first is not None
    assert agree_change(o, 0, datetime(2027, 1, 1, tzinfo=UTC)).changes[0].agreed_at == first
    with pytest.raises(ValueError):
        agree_change(o, 3)
    assert add_change(bouquet(), ChangeIn(note="x", agreed=True), NOW).changes[0].agreed_at


def test_message_says_old_and_new_price_and_the_new_date():
    o = add_change(
        bouquet(), ChangeIn(note="2 extra flowers", price_delta=350, new_due_date="2027-01-20"), NOW
    )
    msg = build_change_message(o, 0, "INR").message
    assert msg.startswith("Hi Ravi!") and "2 extra flowers" in msg
    assert (
        "from ₹1,200 to ₹1,550" in msg
        and "20 Jan 2027" in msg
        and msg.endswith("go ahead with this?")
    )
    same = add_change(bouquet(), ChangeIn(note="colour"), NOW)
    text = build_change_message(same, 0, "INR").message
    assert "stays ₹1,200" in text and "ready by" not in text
    down = add_change(bouquet(), ChangeIn(note="less", price_delta=-100), NOW)
    assert "comes down from ₹1,200 to ₹1,100" in build_change_message(down, 0, "INR").message
    with pytest.raises(ValueError):
        build_change_message(o, 5, "INR")


# ---- through the API ----


def test_api_change_flow_and_survives_editing_and_paying():
    client = TestClient(main.app)
    client.put("/profile", json={"hourly_rate": 100, "packaging_cost": 50, "courier_cost": 80})
    order = client.post(
        "/orders", json={"customer": "Ravi", "item": "Purple bouquet", "quoted_price": 1200}
    ).json()
    url = f"/orders/{order['id']}"
    r = client.post(f"{url}/changes", json={"note": "2 extra flowers", "price_delta": 350})
    assert r.status_code == 201 and r.json()["quoted_price"] == 1550
    assert client.post(f"{url}/changes", json={"note": " "}).status_code == 422
    assert (
        client.post(f"{url}/changes", json={"note": "x", "price_delta": -9999}).status_code == 422
    )
    assert "from ₹1,200 to ₹1,550" in client.get(f"{url}/changes/0/message").json()["message"]
    assert client.get(f"{url}/changes/4/message").status_code == 422
    agreed = client.post(f"{url}/changes/0/agree").json()
    assert agreed["changes"][0]["agreed_at"] is not None
    # editing other details keeps the change and the price
    edited = client.patch(url, json={"notes": "lilac not purple"}).json()
    assert edited["quoted_price"] == 1550 and len(edited["changes"]) == 1
    # paying: the cost suggestion uses Shop settings, and it lowers earnings per hour
    costs = client.get(f"{url}/suggested-costs").json()
    assert costs["amount"] == 130 and "courier ₹80" in costs["summary"]
    paid = client.patch(
        url, json={"paid": True, "hours": 5, "other_costs": 130, "price_charged": 1550}
    ).json()
    assert paid["per_hour"] == (1550 - 0 - 130) / 5
    assert client.post(f"{url}/changes", json={"note": "late"}).status_code == 422
    assert client.post("/orders/999/changes", json={"note": "x"}).status_code == 404
    assert client.get("/orders/999/suggested-costs").status_code == 404


def test_costs_are_in_the_csv():
    client = TestClient(main.app)
    client.post("/orders", json={"customer": "A", "item": "B", "quoted_price": 10})
    assert "other_costs" in client.get("/orders.csv").text.splitlines()[0]
