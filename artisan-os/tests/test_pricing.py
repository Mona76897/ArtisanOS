import pytest

from core.pricing import calculate_price


def test_no_fees_is_materials_plus_labour():
    result = calculate_price(materials_cost=150, hours=3, hourly_rate=100)
    assert result.labour == 300
    assert result.fees == 0
    assert result.price == 450


def test_fees_are_grossed_up_not_added_on_top():
    # base = 100 + 2 * 50 = 200. With 10% fee on the sale price, price = 200 / 0.9 = 222.22 -> 223
    result = calculate_price(materials_cost=100, hours=2, hourly_rate=50, fee_pct=0.10)
    assert result.price == 223
    # After the fee is taken off the sale price you still keep at least the base cost.
    assert result.price - result.fees >= 200


def test_you_keep_the_base_after_fees_for_many_inputs():
    for materials in (0, 37.5, 480):
        for hours in (0, 1.5, 6):
            result = calculate_price(materials, hours, 120, fee_pct=0.13, fixed_fee=5)
            base = materials + hours * 120
            assert result.price - result.fees >= base - 0.01


def test_rounds_up_to_the_requested_step():
    result = calculate_price(materials_cost=101, hours=0, hourly_rate=0, round_to=10)
    assert result.price == 110


def test_exact_values_do_not_round_up_by_accident():
    result = calculate_price(materials_cost=200, hours=0, hourly_rate=0, round_to=10)
    assert result.price == 200


def test_fixed_fee_is_included():
    result = calculate_price(materials_cost=100, hours=0, hourly_rate=0, fixed_fee=20)
    assert result.price == 120
    assert result.fees == 20


@pytest.mark.parametrize(
    "kwargs",
    [
        {"materials_cost": -1, "hours": 1, "hourly_rate": 1},
        {"materials_cost": 1, "hours": -1, "hourly_rate": 1},
        {"materials_cost": 1, "hours": 1, "hourly_rate": -1},
        {"materials_cost": 1, "hours": 1, "hourly_rate": 1, "fee_pct": 1.0},
        {"materials_cost": 1, "hours": 1, "hourly_rate": 1, "fee_pct": -0.1},
        {"materials_cost": 1, "hours": 1, "hourly_rate": 1, "round_to": 0},
    ],
)
def test_invalid_input_raises(kwargs):
    with pytest.raises(ValueError):
        calculate_price(**kwargs)


def test_packaging_courier_and_margin_line_items():
    # labour = 2 * 50 = 100; cost_base = 100 + 20 + 100 = 220; margin 10% = 22; courier 30
    result = calculate_price(
        materials_cost=100,
        hours=2,
        hourly_rate=50,
        packaging_cost=20,
        courier_cost=30,
        margin_pct=0.10,
    )
    assert result.labour == 100
    assert result.packaging == 20
    assert result.courier == 30
    assert result.margin == 22
    assert result.price == 272


def test_margin_is_not_applied_to_courier():
    with_courier = calculate_price(100, 0, 0, courier_cost=100, margin_pct=0.5)
    without_courier = calculate_price(100, 0, 0, margin_pct=0.5)
    assert with_courier.price - without_courier.price == 100


def test_line_items_and_fees_together_still_protect_your_earnings():
    result = calculate_price(
        materials_cost=100,
        hours=2,
        hourly_rate=50,
        packaging_cost=20,
        courier_cost=30,
        margin_pct=0.10,
        fee_pct=0.10,
    )
    assert result.price == 303  # 272 / 0.9 = 302.22 rounded up
    assert result.price - result.fees >= 272


def test_negative_new_inputs_raise():
    for field in ("packaging_cost", "courier_cost", "margin_pct"):
        with pytest.raises(ValueError):
            calculate_price(10, 1, 1, **{field: -1})
