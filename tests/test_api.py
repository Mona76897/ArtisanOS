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
