from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api import main
from core.orders import Order
from core.profile import SellerProfile
from core.receipt import build_receipt
from core.reminder import build_reminder
from core.storage import SQLiteStorage

PAID = datetime(2026, 12, 10, 20, 0, tzinfo=UTC)  # 1:30 am on the 11th in India


def order(**kw) -> Order:
    data = dict(
        id=1,
        customer="Priya",
        item="Bouquet",
        quoted_price=800,
        status="delivered",
        created_at=PAID.isoformat(),
        delivered_at=PAID.isoformat(),
    )
    data.update(kw)
    return Order(**data)


def test_receipt_uses_what_was_really_paid_method_and_india_date():
    r = build_receipt(order(paid_at=PAID.isoformat(), price_charged=650, pay_method="upi"), "INR")
    assert "₹650 by UPI" in r.message and "11 Dec 2026" in r.message
    assert r.message.startswith("Hi Priya!")


def test_receipt_includes_reference_only_when_given():
    paid = dict(paid_at=PAID.isoformat())
    assert "Reference: T9" in build_receipt(order(pay_ref="T9", **paid), "INR").message
    assert "Reference" not in build_receipt(order(**paid), "INR").message


def test_no_receipt_before_payment():
    with pytest.raises(ValueError, match="not been paid"):
        build_receipt(order(), "INR")


def test_upi_id_is_validated_and_trimmed():
    assert SellerProfile(hourly_rate=1, upi_id=" mona@okaxis ").upi_id == "mona@okaxis"
    assert SellerProfile(hourly_rate=1).upi_id == ""
    for bad in ["mona", "@bank", "a b@bank", "mona@"]:
        with pytest.raises(ValidationError):
            SellerProfile(hourly_rate=1, upi_id=bad)


def test_reminder_shows_upi_id_only_when_saved():
    today = PAID.date()
    assert "UPI ID: mona@okaxis" in build_reminder(order(), "INR", today, "mona@okaxis").message
    assert "UPI ID" not in build_reminder(order(), "INR", today).message


def test_quote_with_advance_shows_upi_id():
    from core.quote import build_quote

    profile = SellerProfile(hourly_rate=100, upi_id="mona@okaxis")
    assert "UPI ID: mona@okaxis" in build_quote(profile, "x", 10, 1, deposit_pct=0.5).message
    assert "UPI ID" not in build_quote(profile, "x", 10, 1).message


def test_api_receipt_and_reminder_flow(tmp_path):
    store = SQLiteStorage(tmp_path / "r.db")
    main.app.dependency_overrides[main.get_storage] = lambda: store
    try:
        client = TestClient(main.app)
        client.put("/profile", json={"hourly_rate": 100, "upi_id": "mona@okaxis"})
        assert (
            client.put("/profile", json={"hourly_rate": 100, "upi_id": "nope"}).status_code == 422
        )
        o = client.post(
            "/orders", json={"customer": "Asha", "item": "Keychain", "quoted_price": 179}
        ).json()
        assert client.get(f"/orders/{o['id']}/receipt").status_code == 409
        client.patch(f"/orders/{o['id']}", json={"status": "delivered"})
        assert "mona@okaxis" in client.get(f"/orders/{o['id']}/reminder").json()["message"]
        client.patch(f"/orders/{o['id']}", json={"paid": True, "pay_method": "cash"})
        msg = client.get(f"/orders/{o['id']}/receipt").json()["message"]
        assert "₹179 by cash" in msg
        assert client.get("/orders/999/receipt").status_code == 404
    finally:
        main.app.dependency_overrides.clear()
