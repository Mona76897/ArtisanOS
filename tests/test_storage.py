import pytest
from pydantic import ValidationError

from core.listing import Listing
from core.pricing import calculate_price
from core.profile import SellerProfile
from core.storage import SQLiteStorage


@pytest.fixture
def storage(tmp_path):
    return SQLiteStorage(tmp_path / "test.db")


def make_listing(title="Handmade Crochet Keychain"):
    return Listing(
        title=title,
        tags=["crochet", "keychain", "handmade"],
        caption="A tiny crochet keychain made with love. DM to order!",
    )


def test_profile_is_none_until_saved(storage):
    assert storage.get_profile() is None


def test_profile_round_trip_and_overwrite(storage):
    storage.save_profile(SellerProfile(hourly_rate=100, voice="warm and playful"))
    saved = storage.get_profile()
    assert saved.hourly_rate == 100
    assert saved.voice == "warm and playful"

    storage.save_profile(SellerProfile(hourly_rate=150))
    assert storage.get_profile().hourly_rate == 150
    assert storage.get_profile().voice == ""


def test_profiles_are_separate_per_user(storage):
    storage.save_profile(SellerProfile(hourly_rate=100), user_id="a")
    assert storage.get_profile(user_id="b") is None


def test_profile_requires_hourly_rate_and_rejects_bad_values():
    with pytest.raises(ValidationError):
        SellerProfile()
    with pytest.raises(ValidationError):
        SellerProfile(hourly_rate=-1)
    with pytest.raises(ValidationError):
        SellerProfile(hourly_rate=100, fee_pct=1.0)


def test_listings_come_back_newest_first_and_respect_limit(storage):
    price = calculate_price(100, 1, 100)
    first = storage.save_listing(make_listing("First Keychain"), price)
    second = storage.save_listing(make_listing("Second Keychain"), price, notes="blue yarn")

    items = storage.list_listings()
    assert [i.id for i in items] == [second, first]
    assert items[0].notes == "blue yarn"
    assert items[0].price.price == price.price
    assert len(storage.list_listings(limit=1)) == 1


def test_listings_are_separate_per_user(storage):
    storage.save_listing(make_listing(), calculate_price(10, 1, 10), user_id="a")
    assert storage.list_listings(user_id="b") == []


def test_get_update_and_delete_listing(storage):
    price = calculate_price(materials_cost=100, hours=1, hourly_rate=50)
    listing_id = storage.save_listing(make_listing(), price, notes="cotton")

    assert storage.get_listing(listing_id).listing.title == "Handmade Crochet Keychain"

    edited = make_listing("Crochet Keychain, Red")
    saved = storage.update_listing(listing_id, edited)
    assert saved.listing.title == "Crochet Keychain, Red"
    assert saved.price.price == price.price  # editing text never changes the price
    assert saved.notes == "cotton"

    assert storage.delete_listing(listing_id) is True
    assert storage.get_listing(listing_id) is None
    assert storage.delete_listing(listing_id) is False


def test_update_and_delete_missing_listing_do_nothing(storage):
    assert storage.update_listing(999, make_listing()) is None
    assert storage.delete_listing(999) is False


def test_one_user_cannot_touch_anothers_listing(storage):
    price = calculate_price(materials_cost=100, hours=1, hourly_rate=50)
    listing_id = storage.save_listing(make_listing(), price, user_id="a")
    assert storage.get_listing(listing_id, user_id="b") is None
    assert storage.update_listing(listing_id, make_listing("Other"), user_id="b") is None
    assert storage.delete_listing(listing_id, user_id="b") is False
    assert storage.get_listing(listing_id, user_id="a") is not None


def test_orders_roundtrip_update_delete_and_isolation(storage):
    from core.orders import OrderIn, new_order

    data = new_order(OrderIn(customer="Priya", item="Bouquet", quoted_price=800))
    order = storage.add_order(data, user_id="a")
    assert order.id and order.created_at
    assert storage.get_order(order.id, user_id="a").item == "Bouquet"
    assert storage.get_order(order.id, user_id="b") is None
    assert [o.id for o in storage.list_orders(user_id="a")] == [order.id]
    assert storage.list_orders(user_id="b") == []

    changed = data.model_copy(update={"notes": "red and blue"})
    assert storage.update_order(order.id, changed, user_id="a").notes == "red and blue"
    assert storage.update_order(order.id, changed, user_id="b") is None

    assert storage.delete_order(order.id, user_id="b") is False
    assert storage.delete_order(order.id, user_id="a") is True
    assert storage.get_order(order.id, user_id="a") is None
