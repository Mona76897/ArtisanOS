from core.pricing import calculate_price
from core.profile import SellerProfile
from core.quote import build_quote, money

PROFILE = SellerProfile(hourly_rate=100, packaging_cost=15, margin_pct=0.15)


def test_price_matches_listing_maths():
    q = build_quote(PROFILE, "bouquet", materials_cost=300, hours=4)
    assert q.price == 823  # same figure the listing flow gives
    assert q.price == calculate_price(300, 4, 100, packaging_cost=15, margin_pct=0.15).price
    assert "₹823" in q.message


def test_message_includes_name_days_and_deposit():
    q = build_quote(PROFILE, "bouquet", 300, 4, customer="Priya", days=5, deposit_pct=0.5)
    assert q.deposit == round(823 * 0.5)
    assert q.message.startswith("Hi Priya!")
    assert "5 days" in q.message and "in advance" in q.message


def test_no_deposit_or_days_lines_when_not_given():
    q = build_quote(PROFILE, "keychain", 40, 1)
    assert "advance" not in q.message and "ready in" not in q.message
    assert q.message.startswith("Hi!")


def test_one_day_is_singular():
    assert "1 day." in build_quote(PROFILE, "x", 10, 1, days=1).message


def test_money_format():
    assert money(1234, "INR") == "₹1,234"
    assert money(12.5, "INR") == "₹12.50"
    assert money(5, "CHF") == "CHF 5"
