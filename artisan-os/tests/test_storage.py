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
