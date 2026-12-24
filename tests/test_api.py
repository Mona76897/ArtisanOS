import pytest
from fastapi.testclient import TestClient

import api.main as main
from core.listing import Listing, ListingError
from core.storage import SQLiteStorage

client = TestClient(main.app)

FORM = {"materials_cost": "100", "hours": "2", "hourly_rate": "50", "fee_pct": "0.1"}
IMAGE = {"image": ("a.jpg", b"123", "image/jpeg")}

FAKE_LISTING = Listing(
    title="Handmade Crochet Bookmark",
    tags=["crochet", "bookmark", "handmade"],
    caption="A tiny crochet bookmark for your next read. Message me to order!",
)


@pytest.fixture(autouse=True)
def fake_model(monkeypatch):
    monkeypatch.setattr(main, "generate_listing", lambda *a, **k: FAKE_LISTING)


@pytest.fixture(autouse=True)
def storage(tmp_path):
    store = SQLiteStorage(tmp_path / "api-test.db")
    main.app.dependency_overrides[main.get_storage] = lambda: store
    yield store
    main.app.dependency_overrides.clear()


def post(files=IMAGE, data=None):
    return client.post("/listing", files=files, data=FORM if data is None else data)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_happy_path_returns_listing_and_price():
    r = post()
    assert r.status_code == 200
    body = r.json()
    assert body["listing"]["title"] == FAKE_LISTING.title
    assert body["price"]["price"] == 223


def test_rejects_non_image():
    r = post(files={"image": ("a.pdf", b"123", "application/pdf")})
    assert r.status_code == 415


def test_rejects_oversized_image():
    big = b"0" * (main.MAX_IMAGE_BYTES + 1)
    r = post(files={"image": ("a.jpg", big, "image/jpeg")})
    assert r.status_code == 413


def test_rejects_negative_cost():
    r = post(data=dict(FORM, materials_cost="-5"))
    assert r.status_code == 422


def test_model_failure_is_a_502_and_nothing_is_saved(monkeypatch, storage):
    def boom(*a, **k):
        raise ListingError("model down")

    monkeypatch.setattr(main, "generate_listing", boom)
    r = post()
    assert r.status_code == 502
    assert storage.list_listings() == []


def test_profile_is_404_until_saved_then_round_trips():
    assert client.get("/profile").status_code == 404
    saved = client.put("/profile", json={"hourly_rate": 120, "voice": "warm", "margin_pct": 0.1})
    assert saved.status_code == 200
    body = client.get("/profile").json()
    assert body["hourly_rate"] == 120
    assert body["voice"] == "warm"


def test_profile_rejects_bad_values():
    assert client.put("/profile", json={"hourly_rate": -1}).status_code == 422
    assert client.put("/profile", json={"voice": "no rate given"}).status_code == 422


def test_listing_uses_saved_profile_when_fields_are_left_out():
    client.put(
        "/profile",
        json={
            "hourly_rate": 50,
            "packaging_cost": 20,
            "courier_cost": 30,
            "margin_pct": 0.1,
        },
    )
    # Only the per-item inputs are sent. Matches the 272 worked example in the pricing tests.
    r = post(data={"materials_cost": "100", "hours": "2"})
    assert r.status_code == 200
    assert r.json()["price"]["price"] == 272


def test_explicit_form_values_override_the_profile():
    client.put("/profile", json={"hourly_rate": 50})
    r = post(data={"materials_cost": "100", "hours": "2", "hourly_rate": "100"})
    assert r.json()["price"]["labour"] == 200


def test_missing_rate_and_no_profile_is_a_clear_422():
    r = post(data={"materials_cost": "100", "hours": "2"})
    assert r.status_code == 422
    assert "profile" in r.json()["detail"].lower()


def test_saved_voice_is_passed_to_the_model(monkeypatch):
    seen = {}

    def capture(*args, **kwargs):
        seen.update(kwargs)
        return FAKE_LISTING

    monkeypatch.setattr(main, "generate_listing", capture)
    client.put("/profile", json={"hourly_rate": 50, "voice": "warm and minimalist"})
    post(data={"materials_cost": "100", "hours": "2"})
    assert seen["voice"] == "warm and minimalist"

    post(data={"materials_cost": "100", "hours": "2", "voice": "playful"})
    assert seen["voice"] == "playful"


def test_generated_listings_are_saved_and_listed_newest_first():
    first = post().json()["id"]
    second = post(data=dict(FORM, notes="blue yarn")).json()["id"]
    history = client.get("/listings").json()
    assert [h["id"] for h in history] == [second, first]
    assert history[0]["notes"] == "blue yarn"
    assert history[0]["listing"]["title"] == FAKE_LISTING.title


BLANKS = {
    "hourly_rate": "",
    "packaging_cost": "",
    "courier_cost": "",
    "margin_pct": "",
    "fee_pct": "",
    "fixed_fee": "",
}


def test_blank_fields_use_the_saved_profile():
    # This is exactly what Swagger sends when the optional boxes are emptied.
    client.put(
        "/profile",
        json={"hourly_rate": 100, "packaging_cost": 15, "margin_pct": 0.15},
    )
    r = post(data={"materials_cost": "300", "hours": "4", "notes": "", "voice": "", **BLANKS})
    assert r.status_code == 200
    assert r.json()["price"]["price"] == 823


def test_non_numeric_override_is_a_clear_422():
    client.put("/profile", json={"hourly_rate": 100})
    r = post(data={"materials_cost": "300", "hours": "4", "hourly_rate": "abc"})
    assert r.status_code == 422
    assert "hourly_rate" in r.json()["detail"]


def test_negative_override_and_fee_of_100_percent_are_422():
    client.put("/profile", json={"hourly_rate": 100})
    base = {"materials_cost": "300", "hours": "4"}
    assert post(data=dict(base, courier_cost="-5")).status_code == 422
    assert post(data=dict(base, fee_pct="1")).status_code == 422


def test_web_page_is_served_at_root_and_does_not_hide_the_api():
    page = client.get("/")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    assert "Artisan OS" in page.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/styles.css").status_code == 200
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/docs").status_code == 200


def test_edit_listing_changes_text_but_not_price():
    created = post().json()
    edit = {
        "title": "Crochet Bookmark in Blue",
        "tags": ["a1", "b2", "c3"],
        "caption": "New words for the caption.",
    }
    r = client.put(f"/listings/{created['id']}", json=edit)
    assert r.status_code == 200
    assert r.json()["listing"]["title"] == "Crochet Bookmark in Blue"
    assert r.json()["price"]["price"] == created["price"]["price"]
    assert client.get("/listings").json()[0]["listing"]["caption"] == "New words for the caption."


def test_edit_listing_validates_and_404s():
    created = post().json()
    too_few_tags = {"title": "Fine title", "tags": ["one"], "caption": "A caption."}
    assert client.put(f"/listings/{created['id']}", json=too_few_tags).status_code == 422
    ok = {"title": "Fine title", "tags": ["a1", "b2", "c3"], "caption": "A caption."}
    assert client.put("/listings/999", json=ok).status_code == 404


def test_delete_listing():
    created = post().json()
    assert client.delete(f"/listings/{created['id']}").status_code == 204
    assert client.get("/listings").json() == []
    assert client.delete(f"/listings/{created['id']}").status_code == 404


def test_csv_export_has_a_row_per_listing_and_blocks_formulas(monkeypatch):
    evil = Listing(title="=HYPERLINK(1)", tags=["a1", "b2", "c3"], caption="Line one, with comma")
    monkeypatch.setattr(main, "generate_listing", lambda *a, **k: evil)
    post(data={**FORM, "notes": "+cmd"})
    r = client.get("/listings.csv")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    import csv as csvlib
    import io

    rows = list(csvlib.reader(io.StringIO(r.text.lstrip("﻿"))))
    assert rows[0][:3] == ["id", "date", "title"]
    assert len(rows) == 2
    assert rows[1][2] == "'=HYPERLINK(1)"
    assert rows[1][6] == "Line one, with comma"
    assert rows[1][7] == "'+cmd"
    assert rows[1][3] == "223.0" or rows[1][3] == "223"


# ---------------------------------------------------------------- orders

ORDER = {"customer": "Priya", "item": "Flower bouquet", "quoted_price": 800, "materials_cost": 300}


def make_order(**extra):
    r = client.post("/orders", json={**ORDER, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_create_and_list_orders_newest_first():
    first = make_order()
    second = make_order(customer="Anu", source="in_person")
    assert first["status"] == "making" and first["paid_at"] is None
    listed = client.get("/orders").json()
    assert [o["id"] for o in listed] == [second["id"], first["id"]]
    assert listed[0]["source"] == "in_person"


def test_create_order_validates():
    assert client.post("/orders", json={**ORDER, "quoted_price": -1}).status_code == 422
    assert client.post("/orders", json={**ORDER, "customer": ""}).status_code == 422
    assert client.post("/orders", json={**ORDER, "source": "tv"}).status_code == 422
    bad_date = client.post("/orders", json={**ORDER, "due_date": "soon"})
    assert bad_date.status_code == 422
    assert "due_date" in bad_date.json()["detail"]


def test_order_flow_delivered_then_paid_with_a_friend_price():
    order = make_order()
    url = f"/orders/{order['id']}"
    ready = client.patch(url, json={"status": "delivered"}).json()
    assert ready["delivered_at"] is not None
    assert ready["owed"] == 800 and ready["amount"] == 800 and ready["per_hour"] is None

    summary = client.get("/orders/summary").json()
    assert summary["owed_total"] == 800 and summary["owed_count"] == 1

    paid = client.patch(
        url,
        json={"paid": True, "price_charged": 650, "hours": 5, "pay_method": "upi", "pay_ref": "T9"},
    ).json()
    assert paid["paid_at"] is not None and paid["pay_ref"] == "T9"
    assert paid["owed"] == 0 and paid["amount"] == 650 and paid["per_hour"] == 70

    summary = client.get("/orders/summary").json()
    assert summary["owed_total"] == 0
    assert summary["avg_hourly"] == 70  # (650 - 300) / 5
    assert summary["paid_this_month"] == 650 and summary["discounts_this_month"] == 150


def test_summary_uses_the_saved_hourly_rate():
    assert client.get("/orders/summary").json()["planned_rate"] is None
    client.put("/profile", json={"hourly_rate": 120})
    assert client.get("/orders/summary").json()["planned_rate"] == 120


def test_patch_validates_and_404s_and_can_undo_payment():
    order = make_order()
    url = f"/orders/{order['id']}"
    assert client.patch(url, json={"status": "shipped"}).status_code == 422
    assert client.patch(url, json={"hours": 0}).status_code == 422
    assert client.patch("/orders/999", json={"notes": "x"}).status_code == 404

    client.patch(url, json={"paid": True})
    undone = client.patch(url, json={"paid": False}).json()
    assert undone["paid_at"] is None


def test_blank_hours_clear_the_value():
    order = make_order()
    url = f"/orders/{order['id']}"
    assert client.patch(url, json={"hours": 3}).json()["hours"] == 3
    assert client.patch(url, json={"hours": ""}).json()["hours"] is None


def test_delete_order():
    order = make_order()
    assert client.delete(f"/orders/{order['id']}").status_code == 204
    assert client.get("/orders").json() == []
    assert client.delete(f"/orders/{order['id']}").status_code == 404


def test_starting_one_timer_pauses_the_other():
    a = make_order(item="Bouquet")
    b = make_order(item="Keychain")
    assert client.patch(f"/orders/{a['id']}", json={"timer": "start"}).json()["running"] is True
    started_b = client.patch(f"/orders/{b['id']}", json={"timer": "start"}).json()
    assert started_b["running"] is True
    first = next(o for o in client.get("/orders").json() if o["id"] == a["id"])
    assert first["running"] is False


def test_timer_errors_and_finishing_stops_it():
    order = make_order()
    url = f"/orders/{order['id']}"
    assert client.patch(url, json={"timer": "rewind"}).status_code == 422
    client.patch(url, json={"timer": "start"})
    done = client.patch(url, json={"status": "delivered"}).json()
    assert done["running"] is False and done["timer_started_at"] is None
    assert client.patch(url, json={"timer": "start"}).status_code == 422


def test_quote_needs_profile_then_works():
    body = {"item": "bouquet", "materials_cost": 300, "hours": 4, "deposit_pct": 0.5}
    assert client.post("/quote", json=body).status_code == 422
    client.put("/profile", json={"hourly_rate": 100, "packaging_cost": 15, "margin_pct": 0.15})
    r = client.post("/quote", json=body)
    assert r.status_code == 200
    assert r.json()["price"] == 823
    assert "₹823" in r.json()["message"]
    assert client.post("/quote", json={**body, "hours": 0}).status_code == 422


def test_voice_endpoint_returns_suggestion_and_saves_nothing(monkeypatch):
    from core.voice import VoiceError, VoiceOrder

    seen = {}

    def fake(data, mime):
        seen["mime"] = mime
        return VoiceOrder(heard="hi", customer="Priya", item="bouquet", quoted_price=700)

    monkeypatch.setattr(main, "parse_order_audio", fake)
    c = client
    r = c.post("/orders/voice", files={"audio": ("v.webm", b"abc", "audio/webm")})
    assert r.status_code == 200
    assert r.json()["customer"] == "Priya"
    assert c.get("/orders").json() == []

    def boom(data, mime):
        raise VoiceError("GEMINI_API_KEY is not set")

    monkeypatch.setattr(main, "parse_order_audio", boom)
    r = c.post("/orders/voice", files={"audio": ("v.webm", b"abc", "audio/webm")})
    assert r.status_code == 502
    assert "GEMINI_API_KEY" in r.json()["detail"]


def test_order_with_several_items_is_saved_with_totals():
    lines = [
        {"name": "keychain", "price": 150, "materials_cost": 40, "hours": 1},
        {"name": "bouquet", "price": 700, "materials_cost": 300, "hours": 5},
    ]
    r = client.post("/orders", json={"customer": "Anu", "lines": lines})
    assert r.status_code == 201
    body = r.json()
    assert body["item"] == "keychain + bouquet"
    assert body["quoted_price"] == 850
    assert len(body["lines"]) == 2
    assert client.post("/orders", json={"customer": "Anu"}).status_code == 422


def test_reminder_only_for_orders_that_are_owed():
    order = make_order()
    url = f"/orders/{order['id']}/reminder"
    assert client.get(url).status_code == 409  # still being made
    client.patch(f"/orders/{order['id']}", json={"status": "delivered"})
    body = client.get(url).json()
    assert "₹800" in body["message"] and body["days_waiting"] == 0
    client.patch(f"/orders/{order['id']}", json={"paid": True})
    assert client.get(url).status_code == 409
    assert client.get("/orders/999/reminder").status_code == 404


def test_reminder_uses_the_profile_currency():
    client.put("/profile", json={"hourly_rate": 10, "currency": "USD"})
    order = make_order()
    client.patch(f"/orders/{order['id']}", json={"status": "delivered"})
    assert "$800" in client.get(f"/orders/{order['id']}/reminder").json()["message"]


def test_orders_csv_has_header_rows_and_blocks_formulas():
    assert client.get("/orders.csv").text.lstrip("\ufeff").startswith("id,date,customer")
    client.post(
        "/orders", json={"customer": "=HYPERLINK(1)", "item": "Keychain", "quoted_price": 150}
    )
    resp = client.get("/orders.csv")
    assert "attachment" in resp.headers["content-disposition"]
    assert resp.headers["content-type"].startswith("text/csv")
    rows = resp.text.lstrip("\ufeff").splitlines()
    assert len(rows) == 2 and "'=HYPERLINK(1)" in rows[1] and "Keychain" in rows[1]
