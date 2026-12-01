from clearing_engine import build_supply_stack, merit_order_clear, validate_segment_curve


def test_merit_order_marginal_price():
    segments = [
        {"unit_code": "A", "segment_no": 1, "price_yuan_mwh": 200, "quantity_mwh": 50},
        {"unit_code": "B", "segment_no": 1, "price_yuan_mwh": 250, "quantity_mwh": 50},
        {"unit_code": "C", "segment_no": 1, "price_yuan_mwh": 280, "quantity_mwh": 50},
    ]
    demand = [{"participant_key": "D", "demand_mwh": 120, "max_price_yuan_mwh": 500}]
    out = merit_order_clear(segments, demand)
    assert out.marginal_price == 280
    assert out.total_cleared_mwh == 120


def test_supply_stack_cumulative():
    segments = [
        {"unit_code": "A", "segment_no": 1, "price_yuan_mwh": 100, "quantity_mwh": 30},
        {"unit_code": "B", "segment_no": 1, "price_yuan_mwh": 120, "quantity_mwh": 20},
    ]
    stack = build_supply_stack(segments)
    assert stack[-1]["cumulative_mwh"] == 50


def test_validate_non_monotonic_segments():
    bad = [
        {"unit_code": "X", "segment_no": 1, "price_yuan_mwh": 300, "quantity_mwh": 10},
        {"unit_code": "X", "segment_no": 2, "price_yuan_mwh": 250, "quantity_mwh": 10},
    ]
    issues = validate_segment_curve(bad)
    assert any("非递减" in x for x in issues)